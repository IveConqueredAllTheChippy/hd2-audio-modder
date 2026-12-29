"""
A drawing of a sound, with a playhead, a selection and zoom
"""
import tkinter

import numpy as np

from audio_clip import AudioClip

PALETTES = {
    "super_earth": {"background": "#0f1115", "wave": "#f5d020", "ghost": "#3a3f48", "selection": "#2f3540", "playhead": "#ffffff", "text": "#8a9099", "line": "#262b33"},
    "dark_mode": {"background": "#262626", "wave": "#007fff", "ghost": "#555555", "selection": "#404858", "playhead": "#ffffff", "text": "#aaaaaa", "line": "#404040"},
    "light_mode": {"background": "#f5f5f5", "wave": "#007fff", "ghost": "#cccccc", "selection": "#cfe4ff", "playhead": "#000000", "text": "#666666", "line": "#dddddd"},
}
DEFAULT_THEME = "super_earth"


def format_time(seconds: float) -> str:
    hundredths = max(0, round(float(seconds)*100))
    return f"{hundredths//6000}:{hundredths%6000/100:05.2f}"


class WaveformView(tkinter.Canvas):
    """
    on_seek(seconds) is called for a click, on_select(start, end) when a range is dragged.
    All positions in here are seconds.
    """

    def __init__(self, parent, theme: str = DEFAULT_THEME, height: int = 60, editable: bool = False,
                 on_seek=None, on_select=None, on_zoom=None):
        super().__init__(parent, height=height, highlightthickness=0, borderwidth=0)
        self.editable = editable
        self.on_seek = on_seek
        self.on_select = on_select
        self.on_zoom = on_zoom
        self.clip: AudioClip | None = None
        self.ghost: AudioClip | None = None
        self.position = 0.0
        self.selection: tuple[float, float] | None = None
        self.view = (0.0, 1.0)
        self.message = ""
        self.drag_start = None
        self.redraw_job = None
        self.set_theme(theme)
        self.bind("<Configure>", lambda event: self.redraw_soon())
        self.bind("<Button-1>", self._pressed)
        self.bind("<B1-Motion>", self._dragged)
        self.bind("<ButtonRelease-1>", self._released)
        self.bind("<Destroy>", self._destroyed)
        if editable:
            self.configure(cursor="xterm")
            self.bind("<MouseWheel>", lambda event: self._wheel(event.x, event.delta, event.state))
            self.bind("<Button-4>", lambda event: self._wheel(event.x, 120, event.state))
            self.bind("<Button-5>", lambda event: self._wheel(event.x, -120, event.state))

    # --- contents

    def set_theme(self, theme: str):
        self.colors = PALETTES.get(theme, PALETTES[DEFAULT_THEME])
        self.configure(background=self.colors["background"])
        self.redraw_soon()

    def set_clip(self, clip: AudioClip | None, ghost: AudioClip | None = None, keep_view: bool = False, message: str = ""):
        """
        ghost: another version of the sound that is drawn behind this one
        """
        self.clip = clip
        self.ghost = ghost
        self.message = message
        if keep_view and clip is not None:
            length = min(self.view[1] - self.view[0], self.total)
            start = min(self.view[0], self.total - length)
            self.view = (start, start + length)
        else:
            self.view = (0.0, self.total)
            self.position = 0.0
            self.selection = None
        self.redraw_soon()

    @property
    def total(self) -> float:
        return max(self.clip.duration, 1e-4) if self.clip is not None else 1.0

    def set_position(self, seconds: float):
        self.position = seconds
        self._draw_playhead()

    def set_selection(self, selection: tuple[float, float] | None):
        self.selection = selection
        self._draw_selection()

    def set_view(self, start: float, end: float):
        length = min(max(end - start, 0.002), self.total)
        start = min(max(start, 0.0), self.total - length)
        self.view = (start, start + length)
        self.redraw_soon()
        if self.on_zoom is not None:
            self.on_zoom()

    def zoom(self, factor: float, center: float | None = None):
        start, end = self.view
        if center is None:
            center = self.position if start <= self.position <= end else (start + end)/2
        self.set_view(center - (center - start)*factor, center + (end - center)*factor)

    # --- positions

    def to_x(self, seconds: float) -> float:
        start, end = self.view
        return (seconds - start)/(end - start)*self.winfo_width()

    def to_seconds(self, x: float) -> float:
        start, end = self.view
        return min(max(start + x/max(1, self.winfo_width())*(end - start), 0.0), self.total)

    # --- mouse

    def _pressed(self, event):
        if self.clip is None:
            return
        self.focus_set()
        self.drag_start = event.x
        if self.editable and event.state & 0x1 and self.selection is not None: # shift: move the nearer end
            start, end = self.selection
            clicked = self.to_seconds(event.x)
            self.drag_start = self.to_x(end if abs(clicked - start) < abs(clicked - end) else start)
            self._dragged(event)

    def _dragged(self, event):
        if self.clip is None or self.drag_start is None:
            return
        if not self.editable:
            self.set_position(self.to_seconds(event.x))
        elif abs(event.x - self.drag_start) > 3:
            if event.x < 0 or event.x > self.winfo_width():
                step = (self.view[1] - self.view[0])*0.03*(1 if event.x > 0 else -1)
                anchor = self.to_seconds(self.drag_start)
                self.set_view(self.view[0] + step, self.view[1] + step)
                self.drag_start = self.to_x(anchor)
            start, end = sorted((self.to_seconds(self.drag_start), self.to_seconds(event.x)))
            self.set_selection((start, end))
            if self.on_select is not None:
                self.on_select(start, end)

    def _released(self, event):
        if self.clip is None or self.drag_start is None:
            return
        moved = abs(event.x - self.drag_start) > 3
        self.drag_start = None
        if self.editable and moved:
            return
        if self.editable:
            self.set_selection(None)
        position = self.to_seconds(event.x)
        self.set_position(position)
        if self.on_seek is not None:
            self.on_seek(position)

    def _wheel(self, x, delta, state):
        if self.clip is None:
            return
        if state & 0x1: # shift
            step = (self.view[1] - self.view[0])*0.15*(-1 if delta > 0 else 1)
            self.set_view(self.view[0] + step, self.view[1] + step)
        else:
            self.zoom(0.8 if delta > 0 else 1.25, self.to_seconds(x))

    # --- drawing

    def _destroyed(self, event):
        if event.widget is self and self.redraw_job is not None:
            self.after_cancel(self.redraw_job)
            self.redraw_job = None

    def redraw_soon(self):
        if self.redraw_job is None:
            self.redraw_job = self.after_idle(self.redraw)

    def redraw(self):
        self.redraw_job = None
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 2 or height < 2:
            return
        ruler = 16 if self.editable else 0
        if self.clip is None:
            self.create_text(width/2, height/2, text=self.message, fill=self.colors["text"])
            return
        self._draw_selection()
        if self.editable:
            self._draw_ruler(width)
        lanes = min(self.clip.channels, 2) if height >= 90 else 1
        lane_height = (height - ruler)/lanes
        for lane in range(lanes):
            middle = ruler + lane_height*(lane + 0.5)
            self.create_line(0, middle, width, middle, fill=self.colors["line"])
            if self.ghost is not None:
                self._draw_wave(self.ghost, lane, lanes, middle, lane_height, width, self.colors["ghost"])
            self._draw_wave(self.clip, lane, lanes, middle, lane_height, width, self.colors["wave"])
        self._draw_playhead()

    def _draw_wave(self, clip: AudioClip, lane: int, lanes: int, middle: float, lane_height: float, width: int, color: str):
        start, end = (round(seconds*clip.sample_rate) for seconds in self.view)
        visible_end = min(end, clip.frames)
        if visible_end <= start or end <= start:
            return
        columns = max(1, round(width*(visible_end - start)/(end - start)))
        envelope = clip.envelope(columns, start, visible_end)
        if lanes == 1:
            low, high = envelope[:, :, 0].min(axis=1), envelope[:, :, 1].max(axis=1)
        else:
            channel = min(lane, clip.channels - 1)
            low, high = envelope[:, channel, 0], envelope[:, channel, 1]
        scale = lane_height*0.47
        x = np.arange(columns)
        top = np.stack([x, middle - np.minimum(high, 1)*scale - 0.5], axis=1)
        bottom = np.stack([x, middle - np.maximum(low, -1)*scale + 0.5], axis=1)[::-1]
        points = np.concatenate([top, bottom]).round(1).ravel().tolist()
        if len(points) >= 6:
            self.create_polygon(points, fill=color, outline=color)

    def _draw_ruler(self, width: int):
        length = self.view[1] - self.view[0]
        step = next((s for s in (0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600)
                     if s*width/length >= 80), 1200)
        for index in range(int(self.view[0]/step), int(self.view[1]/step) + 1):
            x = self.to_x(index*step)
            if x < 0:
                continue
            self.create_line(x, 0, x, 16, fill=self.colors["ghost"])
            label = f"{index*step:.3f}" if step < 0.01 else format_time(index*step)
            self.create_text(x + 4, 8, text=label, anchor="w", fill=self.colors["text"], font=("Segoe UI", 8))

    def _draw_selection(self):
        self.delete("selection")
        if self.selection is None:
            return
        self.create_rectangle(self.to_x(self.selection[0]), 0, self.to_x(self.selection[1]), self.winfo_height(),
                              fill=self.colors["selection"], outline="", tags="selection")
        self.tag_lower("selection")

    def _draw_playhead(self):
        self.delete("playhead")
        if self.clip is None:
            return
        x = self.to_x(self.position)
        if 0 <= x <= self.winfo_width():
            x = min(max(x, 1), self.winfo_width() - 1)
            self.create_line(x, 0, x, self.winfo_height(), fill=self.colors["playhead"], tags="playhead")
