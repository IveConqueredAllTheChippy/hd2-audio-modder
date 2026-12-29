"""
The sound editor: cut, fade, change volume and so on without leaving the program
"""
import os
import threading
import tkinter
import uuid

from tkinter import filedialog, ttk
from tkinter.messagebox import askyesnocancel, showerror

import env

from audio_clip import AudioClip
from const import SUPPORTED_AUDIO_TYPES
from log import logger
from waveform import WaveformView, format_time

UNDO_MEMORY = 600_000_000 # bytes
PLAYER_ID = "editor"

# name -> (lowest, highest frequency); 0 is no limit
FILTERS = {
    "Radio voice": (400, 3000),
    "Muffled, behind a wall": (0, 700),
    "Remove rumble": (90, 0),
    "Remove hiss": (0, 9000),
}


class History:
    """
    Undo and redo. Keeps whole clips, but only as many as fit in the memory limit.
    """

    def __init__(self, clip: AudioClip, limit: int = UNDO_MEMORY):
        self.limit = limit
        self.versions = [("", clip)]
        self.index = 0

    @property
    def clip(self) -> AudioClip:
        return self.versions[self.index][1]

    def add(self, name: str, clip: AudioClip):
        del self.versions[self.index + 1:]
        self.versions.append((name, clip))
        while len(self.versions) > 2 and sum(version.samples.nbytes for _, version in self.versions) > self.limit:
            del self.versions[0]
        self.index = len(self.versions) - 1

    def undo_name(self) -> str:
        return self.versions[self.index][0] if self.index > 0 else ""

    def redo_name(self) -> str:
        return self.versions[self.index + 1][0] if self.index + 1 < len(self.versions) else ""

    def undo(self):
        self.index = max(0, self.index - 1)

    def redo(self):
        self.index = min(len(self.versions) - 1, self.index + 1)


class Tooltip:

    def __init__(self, widget, text: str):
        self.widget = widget
        self.text = text
        self.window = None
        self.job = None
        widget.bind("<Enter>", self.enter, add="+")
        widget.bind("<Leave>", self.leave, add="+")
        widget.bind("<Button>", self.leave, add="+")
        widget.bind("<Destroy>", self.leave, add="+")

    def enter(self, event):
        self.leave()
        self.job = self.widget.after(500, self.show)

    def show(self):
        self.job = None
        self.window = tkinter.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        label = tkinter.Label(self.window, text=self.text, justify="left", background="#2a2e35", foreground="#e8eaed",
                              padx=8, pady=4, wraplength=320)
        label.pack()
        x = self.widget.winfo_rootx()
        self.window.update_idletasks()
        x = max(0, min(x, self.widget.winfo_screenwidth() - self.window.winfo_reqwidth()))
        self.window.wm_geometry(f"+{x}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")

    def leave(self, event=None):
        if self.job is not None:
            self.widget.after_cancel(self.job)
            self.job = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


class SoundEditor:
    """
    on_apply(clip) puts the result in the game's sound; it is called on another thread.
    """

    def __init__(self, parent, title: str, clip: AudioClip, original: AudioClip | None, sound_handler, ui_queue,
                 theme: str, on_apply, on_close=None):
        self.original = original if original is not None else clip
        self.history = History(clip)
        self.applied = clip
        self.sound_handler = sound_handler
        self.ui_queue = ui_queue
        self.on_apply = on_apply
        self.on_close = on_close
        self.clipboard: AudioClip | None = None
        self.playback = None # identifies the running playback
        self.playing_from = 0.0
        self.busy = False
        self.closed = False

        self.root = tkinter.Toplevel(parent)
        self.root.title(f"Sound editor: {title}")
        self.root.geometry("1120x560")
        self.root.minsize(900, 440)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.buttons: list[ttk.Button] = []

        bottom = ttk.Frame(self.root)
        bottom.pack(side="bottom", fill="x", padx=10, pady=(4, 10))
        self.status = ttk.Label(self.root, text="")
        self.status.pack(side="bottom", fill="x", padx=12)
        self.build_playback_bar()
        self.build_edit_bar()

        self.wave = WaveformView(self.root, theme, height=240, editable=True, on_seek=self.seek,
                                 on_select=lambda start, end: self.show_status(), on_zoom=self.update_scrollbar)
        self.scrollbar = ttk.Scrollbar(self.root, orient="horizontal", command=self.scroll)
        self.scrollbar.pack(side="bottom", fill="x", padx=10, pady=(2, 4))
        self.wave.pack(fill="both", expand=True, padx=10)

        apply_button = ttk.Button(bottom, text="Use in game", style="Accent.TButton", command=self.apply)
        apply_button.pack(side="right")
        Tooltip(apply_button, "Put this version in your mod. You still have to export the mod afterwards.")
        self.buttons.append(apply_button)
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right", padx=6)
        self.add_button(bottom, "Save as .wav", self.save_wav, "Save this version as a file")
        self.add_button(bottom, "Start over with another file", self.open_file, "Replace everything with a .wav, .mp3, .ogg, .flac or .m4a file")
        self.add_button(bottom, "Back to the game's sound", self.back_to_original, "Start again from the original sound of the game")

        for keys, action in {"<space>": self.toggle_play, "<Control-z>": self.undo, "<Control-y>": self.redo, "<Control-Z>": self.redo,
                             "<Delete>": self.delete, "<Control-x>": self.cut, "<Control-c>": self.copy, "<Control-v>": self.paste,
                             "<Control-a>": self.select_all, "<Escape>": self.select_nothing,
                             "<Home>": lambda: self.seek(0)}.items():
            self.root.bind(keys, lambda event, action=action: self.shortcut(event, action))
        self.show_clip(keep_view=False)
        self.wave.focus_set()

    # --- widgets

    def add_button(self, parent, text, command, tip="", padx=(0, 4)):
        button = ttk.Button(parent, text=text, command=command, takefocus=False)
        button.pack(side="left", padx=padx)
        if tip:
            Tooltip(button, tip)
        self.buttons.append(button)
        return button

    def build_playback_bar(self):
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", padx=10, pady=(10, 4))
        self.play_button = ttk.Button(bar, text="\u25b6  Play", style="Accent.TButton", command=self.toggle_play, takefocus=False)
        self.play_button.pack(side="left", padx=(0, 4))
        Tooltip(self.play_button, "Plays the selection, or everything after the white line (space bar)")
        self.loop = tkinter.BooleanVar(self.root, False)
        ttk.Checkbutton(bar, text="Repeat", variable=self.loop, takefocus=False).pack(side="left", padx=(0, 8))
        self.add_button(bar, "Play original", self.play_original, "Listen to the game's own sound to compare")
        self.time_label = ttk.Label(bar, text="", font=("Segoe UI", 12))
        self.time_label.pack(side="left", padx=12)
        for text, command, tip in (("Show all", self.show_all, "Zoom out to the whole sound"),
                                   ("+", lambda: self.wave.zoom(0.5), "Zoom in (mouse wheel)"),
                                   ("\u2212", lambda: self.wave.zoom(2), "Zoom out (mouse wheel)")):
            button = ttk.Button(bar, text=text, command=command, takefocus=False, width=3 if len(text) == 1 else -8)
            button.pack(side="right", padx=(4, 0))
            Tooltip(button, tip)
        self.redo_button = ttk.Button(bar, text="Redo", command=self.redo, takefocus=False)
        self.redo_button.pack(side="right", padx=(4, 16))
        self.undo_button = ttk.Button(bar, text="Undo", command=self.undo, takefocus=False)
        self.undo_button.pack(side="right")

    def build_edit_bar(self):
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", padx=10, pady=(4, 8))
        self.add_button(bar, "Keep selection", self.crop, "Throw away everything outside the selection")
        self.add_button(bar, "Delete", self.delete, "Remove the selection (Delete key)")
        self.add_button(bar, "Silence", self.silence, "Make the selection silent without changing the length")
        self.add_button(bar, "Fade in", self.fade_in, "From silent to full volume, over the selection or the first part of the sound")
        self.add_button(bar, "Fade out", self.fade_out, "From full volume to silent, over the selection or the last part of the sound")

        self.volume_menu = self.add_menu(bar, "Volume", (
            ("As loud as the original", self.match_original),
            ("As loud as possible", lambda: self.edit("Louder", AudioClip.normalize, ranged=True, peak_db=-1.0)),
            None,
            ("A lot louder (+6 dB)", lambda: self.change_volume(6)),
            ("A bit louder (+3 dB)", lambda: self.change_volume(3)),
            ("A bit quieter (\u22123 dB)", lambda: self.change_volume(-3)),
            ("A lot quieter (\u22126 dB)", lambda: self.change_volume(-6)),
        ))
        self.speed_menu = self.add_menu(bar, "Speed and pitch", tuple(
            (f"{round(factor*100)} % ({'faster and higher' if factor > 1 else 'slower and lower'})", lambda factor=factor: self.change_speed(factor))
            for factor in (0.5, 0.75, 0.9, 0.95, 1.05, 1.1, 1.25, 1.5, 2.0)
        ))
        self.effects_menu = self.add_menu(bar, "Effects", (
            ("Reverse", lambda: self.edit("Reverse", AudioClip.reverse, ranged=True)),
            ("Remove silence at both ends", lambda: self.edit("Remove silence", AudioClip.trim_silence)),
            None,
            *((name, lambda name=name, limits=limits: self.edit(name, AudioClip.filter, ranged=True, low_hz=limits[0], high_hz=limits[1]))
              for name, limits in FILTERS.items()),
        ))
        self.add_menu(bar, "Add sound", (
            ("Insert a file at the white line", self.insert_file),
            ("Lay a file over the sound, from the white line", self.mix_file),
            None,
            ("Copy the selection", self.copy),
            ("Cut the selection", self.cut),
            ("Paste at the white line", self.paste),
            ("Lay what was copied over the sound", self.mix_clipboard),
        ))

    def add_menu(self, parent, text, entries):
        button = ttk.Menubutton(parent, text=text, takefocus=False)
        menu = tkinter.Menu(button, tearoff=0)
        for entry in entries:
            if entry is None:
                menu.add_separator()
            else:
                menu.add_command(label=entry[0], command=entry[1])
        button.configure(menu=menu)
        button.pack(side="left", padx=(0, 4))
        self.buttons.append(button)
        return menu

    def shortcut(self, event, action):
        action()
        return "break"

    # --- state

    @property
    def clip(self) -> AudioClip:
        return self.history.clip

    def frame(self, seconds: float) -> int:
        return min(max(round(seconds*self.clip.sample_rate), 0), self.clip.frames)

    def selected_frames(self) -> tuple[int, int] | None:
        if self.wave.selection is None:
            return None
        start, end = (self.frame(seconds) for seconds in self.wave.selection)
        return (start, end) if end > start else None

    def show_clip(self, keep_view: bool = True):
        ghost = self.original if self.clip is not self.original else None
        self.wave.set_clip(self.clip, ghost, keep_view=keep_view)
        if self.wave.position > self.clip.duration:
            self.wave.set_position(0)
        if self.wave.selection is not None and self.wave.selection[1] > self.clip.duration + 1e-6:
            self.wave.set_selection(None)
        self.update_scrollbar()
        self.show_status()

    def show_status(self, message: str = ""):
        clip = self.clip
        undo_name, redo_name = self.history.undo_name(), self.history.redo_name()
        self.undo_button.configure(state="normal" if undo_name and not self.busy else "disabled")
        self.redo_button.configure(state="normal" if redo_name and not self.busy else "disabled")
        position = f"{format_time(self.wave.position)} / {format_time(clip.duration)}"
        if self.wave.selection is not None:
            start, end = self.wave.selection
            position += f"    Selected: {format_time(end - start)}"
        self.time_label.configure(text=position)
        if not message:
            details = f"{'Mono' if clip.channels == 1 else 'Stereo' if clip.channels == 2 else f'{clip.channels} channels'}, {clip.sample_rate} Hz"
            if clip.peak() > 1.0:
                details += "    Too loud: the highest parts will be distorted. Try Volume, As loud as possible."
            else:
                details += "    Drag over the wave to select a part. Mouse wheel zooms, Shift + mouse wheel scrolls."
            if clip is not self.original:
                details += "    Grey: the game's sound."
            message = details
        self.status.configure(text=message)

    def set_busy(self, busy: bool, message: str = ""):
        self.busy = busy
        for button in self.buttons:
            button.configure(state="disabled" if busy else "normal")
        self.root.configure(cursor="watch" if busy else "")
        self.show_status(message)

    def run(self, message: str, work, done):
        """
        Do the work on another thread and call done(result) when it is finished
        """
        if self.busy:
            return
        self.set_busy(True, message)

        def finished(result, error):
            if self.closed:
                return
            self.set_busy(False)
            if error is not None:
                showerror(parent=self.root, title="Sound editor", message=str(error) or type(error).__name__)
            else:
                done(result)

        def target():
            result, error = None, None
            try:
                result = work()
            except Exception as e:
                logger.exception("Sound editor")
                error = e
            self.ui_queue.call(finished, result, error)

        threading.Thread(target=target, daemon=True).start()

    # --- edits

    def edit(self, name: str, func, *args, ranged: bool = False, **kwargs):
        """
        ranged: only change the selection, if there is one
        """
        clip = self.clip
        selection = self.selected_frames()
        if ranged and selection is not None:
            kwargs.update(start=selection[0], end=selection[1])
        self.run(f"{name}...", lambda: func(clip, *args, **kwargs), lambda result: self.add_version(name, result))

    def add_version(self, name: str, clip: AudioClip):
        if clip.frames == 0:
            self.show_status("That would leave nothing of the sound.")
            return
        if clip is self.clip:
            self.show_status("There was nothing to change.")
            return
        self.stop()
        same_length = clip.frames == self.clip.frames
        self.history.add(name, clip)
        if not same_length:
            self.wave.set_selection(None)
        self.show_clip(keep_view=same_length)

    def need_selection(self) -> tuple[int, int] | None:
        selection = self.selected_frames()
        if selection is None:
            self.show_status("Select a part first: drag over the wave with the mouse.")
        return selection

    def crop(self):
        if selection := self.need_selection():
            self.edit("Keep selection", AudioClip.slice, *selection)

    def delete(self):
        if selection := self.need_selection():
            position = self.wave.selection[0]
            self.edit("Delete", AudioClip.delete, *selection)
            self.wave.set_position(position)

    def silence(self):
        if self.need_selection():
            self.edit("Silence", AudioClip.silence, ranged=True)

    def fade_length(self) -> int:
        return min(self.clip.frames // 3, 2*self.clip.sample_rate)

    def fade_in(self):
        self.edit("Fade in", AudioClip.fade_in, ranged=True, start=0, end=self.fade_length())

    def fade_out(self):
        self.edit("Fade out", AudioClip.fade_out, ranged=True, start=self.clip.frames - self.fade_length(), end=self.clip.frames)

    def change_volume(self, db: float):
        self.edit("Volume", AudioClip.gain, db, ranged=True)

    def match_original(self):
        original = self.original
        self.edit("As loud as the original", lambda clip: clip.match_loudness(original.loudness()))

    def change_speed(self, factor: float):
        self.edit("Speed", AudioClip.change_speed, factor)

    def ask_file(self) -> str:
        return filedialog.askopenfilename(parent=self.root, title="Choose a sound",
                                          filetypes=[("Sounds", " ".join(f"*{extension}" for extension in SUPPORTED_AUDIO_TYPES))])

    def open_file(self):
        path = self.ask_file()
        if path:
            self.run("Opening the file...", lambda: AudioClip.decode(path), lambda clip: self.add_version("Open file", clip))

    def insert_file(self):
        path = self.ask_file()
        if path:
            clip, position = self.clip, self.frame(self.wave.position)
            self.run("Adding the file...", lambda: clip.insert(position, AudioClip.decode(path)), lambda result: self.add_version("Insert", result))

    def mix_file(self):
        path = self.ask_file()
        if path:
            clip, position = self.clip, self.frame(self.wave.position)
            self.run("Adding the file...", lambda: clip.mix(position, AudioClip.decode(path)), lambda result: self.add_version("Lay over", result))

    def copy(self) -> bool:
        selection = self.need_selection()
        if selection is None:
            return False
        self.clipboard = self.clip.slice(*selection)
        self.show_status("Copied.")
        return True

    def cut(self):
        if self.copy():
            self.delete()

    def paste(self):
        if self.clipboard is None:
            self.show_status("Nothing was copied yet.")
            return
        self.edit("Paste", lambda clip, position, other: clip.insert(position, other), self.frame(self.wave.position), self.clipboard)

    def mix_clipboard(self):
        if self.clipboard is None:
            self.show_status("Nothing was copied yet.")
            return
        self.edit("Lay over", lambda clip, position, other: clip.mix(position, other), self.frame(self.wave.position), self.clipboard)

    def back_to_original(self):
        self.add_version("Back to the original", self.original)

    def undo(self):
        if not self.busy and self.history.undo_name():
            self.stop()
            self.history.undo()
            self.show_clip()

    def redo(self):
        if not self.busy and self.history.redo_name():
            self.stop()
            self.history.redo()
            self.show_clip()

    def select_all(self):
        self.wave.set_selection((0.0, self.clip.duration))
        self.show_status()

    def select_nothing(self):
        self.wave.set_selection(None)
        self.show_status()

    # --- view

    def show_all(self):
        self.wave.set_view(0, self.clip.duration)

    def update_scrollbar(self):
        start, end = self.wave.view
        self.scrollbar.set(start/self.wave.total, end/self.wave.total)

    def scroll(self, action, amount, unit=None):
        start, end = self.wave.view
        if action == "moveto":
            new_start = float(amount)*self.wave.total
        else:
            new_start = start + int(amount)*(end - start)*(0.9 if unit == "pages" else 0.1)
        self.wave.set_view(new_start, new_start + end - start)

    # --- playback

    def seek(self, seconds: float):
        was_playing = self.playback is not None
        self.stop()
        self.wave.set_position(seconds)
        self.show_status()
        if was_playing:
            self.play()

    def toggle_play(self):
        if self.playback is not None:
            self.stop()
        else:
            self.play()

    def play(self):
        if self.wave.selection is not None:
            start, end = self.wave.selection
        else:
            start, end = self.wave.position, self.clip.duration
            if end - start < 0.02:
                start = 0.0
        self.start_playback(self.clip.slice(self.frame(start), self.frame(end)), start)

    def play_original(self):
        self.start_playback(self.original, None)

    def start_playback(self, clip: AudioClip, start: float | None):
        """
        start: where the clip begins in the drawing; None if it is another sound
        """
        self.stop()
        if clip.frames == 0:
            return
        path = os.path.join(env.TMP, f"editor_{uuid.uuid4().hex}.wav")
        clip.to_wav(path)
        playback = self.playback = object()
        self.playing_from = self.wave.position
        try:
            self.sound_handler.play_wave_file(
                PLAYER_ID, path,
                callback=lambda: self.ui_queue.call(self.playback_ended, playback, clip, start),
                update_func=lambda seconds: self.ui_queue.call(self.playback_moved, playback, start, seconds))
        except OSError as e:
            self.playback = None
            showerror(parent=self.root, title="Sound editor", message=str(e))
            return
        self.play_button.configure(text="\u25a0  Stop")

    def playback_moved(self, playback, start, seconds):
        if self.closed or playback is not self.playback or start is None:
            return
        self.wave.set_position(start + seconds)
        self.time_label.configure(text=f"{format_time(start + seconds)} / {format_time(self.clip.duration)}")

    def playback_ended(self, playback, clip, start):
        if self.closed or playback is not self.playback:
            return
        if self.loop.get() and self.sound_handler.audio_id == PLAYER_ID:
            position = self.playing_from
            self.start_playback(clip, start)
            self.playing_from = position
            return
        self.playback = None
        self.play_button.configure(text="\u25b6  Play")
        self.wave.set_position(self.playing_from)
        self.show_status()

    def stop(self):
        if self.playback is None:
            return
        self.playback = None
        if self.sound_handler.audio_id == PLAYER_ID:
            self.sound_handler.kill_sound()
        self.play_button.configure(text="\u25b6  Play")

    # --- results

    def save_wav(self):
        path = filedialog.asksaveasfilename(parent=self.root, title="Save as", defaultextension=".wav", filetypes=[("Wav audio", "*.wav")])
        if path:
            clip = self.clip
            self.run("Saving...", lambda: clip.to_wav(path), lambda _: self.show_status(f"Saved {os.path.basename(path)}."))

    def apply(self, done=None):
        clip = self.clip

        def finished(_):
            self.applied = clip
            self.show_status("Done. This version is in your mod now. Use \"Export mod\" in the main window when you are finished.")
            if done is not None:
                done()
        self.run("Converting...", lambda: self.on_apply(clip), finished)

    def close(self):
        if self.busy:
            return
        if self.clip is not self.applied:
            answer = askyesnocancel(parent=self.root, title="Sound editor", message="Use this version in your mod before closing?")
            if answer is None:
                return
            if answer:
                self.apply(done=self.close)
                return
        self.destroy()

    def destroy(self):
        self.stop()
        self.closed = True
        self.root.destroy()
        if self.on_close is not None:
            self.on_close()
