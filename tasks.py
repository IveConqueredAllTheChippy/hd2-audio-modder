"""
Runs work in the background and brings the results back to the interface.

Tkinter may only be used from the thread that runs its main loop, so callbacks
and progress updates are put in a queue that the main loop empties.
"""
import asyncio
import queue
import threading

from collections import deque
from typing import Any, Callable

from log import logger


class UIQueue:
    """
    Functions that have to run on the interface thread. `call` is safe from any
    thread; `process` has to be called regularly by the interface thread.
    """

    def __init__(self):
        self.pending: queue.SimpleQueue = queue.SimpleQueue()

    def call(self, func: Callable, *args):
        self.pending.put((func, args))

    def process(self, limit: int = 200):
        for _ in range(limit):
            try:
                func, args = self.pending.get_nowait()
            except queue.Empty:
                return
            try:
                func(*args)
            except Exception:
                logger.exception("Error in interface callback")

    def attach(self, widget, interval: int = 30):
        def poll():
            self.process()
            widget.after(interval, poll)
        widget.after(interval, poll)


class EventLoop:

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.run_asyncio_loop, daemon=True)
        self.thread.start()

    def start_task(self, coroutine, *args, **kwargs):
        return asyncio.run_coroutine_threadsafe(coroutine(*args, **kwargs), self.loop)

    def run_asyncio_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()


class TaskManager:
    """
    `schedule` runs tasks one after the other, `schedule_async` runs coroutines
    side by side. Tasks return a tuple, which the callback gets as arguments.
    The next task starts after the callback of the previous one.

    All methods have to be called from the interface thread.
    """

    def __init__(self, ui: UIQueue, on_error: Callable[[str, BaseException], None] | None = None):
        self.ui = ui
        self.on_error = on_error
        self.async_event_loop: EventLoop | None = None
        self.sync_task_queue: deque = deque()
        self.current_task: str | None = None
        self.async_tasks: dict[Any, str] = {}
        self.progress_frame = None

    def set_progress_frame(self, frame):
        self.progress_frame = frame

    def is_busy(self) -> bool:
        return self.current_task is not None or len(self.async_tasks) > 0

    def schedule(self, name, callback, task, *args, **kwargs):
        self.sync_task_queue.append((name, callback, task, args, kwargs))
        if self.current_task is None:
            self._start_next_task()

    def schedule_async(self, name, callback, task, *args, **kwargs):
        if self.async_event_loop is None:
            self.async_event_loop = EventLoop()
        future = self.async_event_loop.start_task(task, *args, **kwargs)
        self.async_tasks[future] = name
        self._update_progress()
        future.add_done_callback(lambda f: self.ui.call(self._async_task_finished, f, callback))

    def clear_pending(self):
        """
        Drop the tasks that have not started yet
        """
        self.sync_task_queue.clear()

    def shutdown_async_tasks(self):
        self.clear_pending()
        for future in list(self.async_tasks):
            future.cancel()

    def _start_next_task(self):
        if not self.sync_task_queue:
            self.current_task = None
            self._update_progress()
            return
        name, callback, task, args, kwargs = self.sync_task_queue.popleft()
        self.current_task = name
        self._update_progress()

        def run():
            result, error = (), None
            try:
                if task is not None:
                    result = task(*args, **kwargs)
            except BaseException as e:
                error = e
            self.ui.call(self._sync_task_finished, name, callback, result, error)

        threading.Thread(target=run, daemon=True).start()

    def _sync_task_finished(self, name, callback, result, error):
        try:
            self._finish(name, callback, result, error)
        finally:
            self._start_next_task()

    def _async_task_finished(self, future, callback):
        name = self.async_tasks.pop(future)
        try:
            if not future.cancelled():
                error = future.exception()
                self._finish(name, callback, None if error else future.result(), error)
        finally:
            self._update_progress()

    def _finish(self, name, callback, result, error):
        if error is None and callback is not None:
            try:
                callback(*result)
            except Exception as e:
                error = e
        if error is not None:
            logger.error(f"Task '{name}' failed", exc_info=error)
            if self.on_error is not None:
                self.on_error(name, error)

    def _update_progress(self):
        if self.progress_frame is None:
            return
        name = self.current_task
        if name is None and self.async_tasks:
            name = next(iter(self.async_tasks.values()))
        if name is None:
            self.progress_frame.set_mode(mode=self.progress_frame.DONE)
            self.progress_frame.set_text("Ready")
        else:
            self.progress_frame.set_mode(mode=self.progress_frame.INDETERMINATE_AUTO)
            self.progress_frame.set_text(name)


def task(func):
    def wrapper(*args, **kwargs):
        result = func(*args, **kwargs)
        return result if type(result) is tuple else (result,)
    return wrapper


def async_task(func):
    async def wrapper(*args, **kwargs):
        result = await func(*args, **kwargs)
        return result if type(result) is tuple else (result,)
    return wrapper
