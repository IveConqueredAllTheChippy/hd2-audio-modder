"""
Everything about one sound event: its layers, how it sounds in the game, and
the actions for all of its sounds at once.
"""
import threading
import tkinter
from collections import OrderedDict
from tkinter import ttk

import numpy as np

from audio_clip import AudioClip, SILENCE_DB, from_db
from editor import Tooltip
from log import logger
from sound_events import INAUDIBLE_DB, LOOP_PREVIEW, BankEvents, Layer, Part, SoundEvent, name_of, volume_at

SAMPLE_RATE = 48000
CLIP_MEMORY = 200*1024*1024 # bytes
TICKED, UNTICKED = "\u2611", "\u2610"
PLAY_TEXT = "\u25b6  Play like in the game"
LONGEST_MIX = 60.0 # seconds


def readable(name: str) -> str:
    return name.replace("_", " ")


def is_gunfire(name: str) -> bool:
    words = name.split("_")
    return "fire" in words and "dry" not in words and "haptics" not in words and words[0] in ("wep", "weapon", "minigun", "strat")


class ClipCache:
    """
    Decoded sounds, so playing an event again doesn't have to decode them
    """

    def __init__(self, get_data):
        self.get_data = get_data
        self.clips: OrderedDict[int, tuple[bytes | bytearray, AudioClip | None]] = OrderedDict()
        self.lock = threading.Lock()

    def get(self, source_id: int) -> AudioClip | None:
        """
        None if the sound can't be decoded
        """
        data = self.get_data(source_id)
        with self.lock:
            known = self.clips.get(source_id)
            if known is not None and known[0] is data:
                self.clips.move_to_end(source_id)
                return known[1]
        try:
            clip = AudioClip.decode(data).converted(SAMPLE_RATE, 2) if data else None
        except (OSError, ValueError):
            clip = None
        with self.lock:
            self.clips[source_id] = (data, clip)
            size = sum(clip.samples.nbytes for _, clip in self.clips.values() if clip is not None)
            while size > CLIP_MEMORY and len(self.clips) > 1:
                _, (_, oldest) = self.clips.popitem(last=False)
                size -= oldest.samples.nbytes if oldest is not None else 0
        return clip


def mix_parts(parts: list[Part], get_clip, distance: float = 0.0) -> AudioClip:
    """
    Lay the sounds of an event over each other, as loud as the game plays them.
    The result is made as loud as possible for a listener that is close, so it
    can be compared between distances.
    """
    near, far = {}, {}
    length = 0
    for index, part in enumerate(parts):
        clip = get_clip(part.source_id)
        if clip is None or not clip.frames:
            continue
        samples = clip.samples
        if part.pitch:
            samples = clip.change_speed(2**(part.pitch/1200)).samples
        times = part.loop
        if times == 0:
            end = part.end if part.end is not None else LOOP_PREVIEW
            times = max(1, int(np.ceil((end - part.start)*SAMPLE_RATE/len(samples))))
        times = min(times, max(1, int(LONGEST_MIX*SAMPLE_RATE/len(samples))))
        if times > 1:
            samples = np.tile(samples, (times, 1))
        if part.end is not None or part.loop == 0:
            end = part.end if part.end is not None else LOOP_PREVIEW
            frames = max(1, int((end - part.start)*SAMPLE_RATE))
            if len(samples) > frames:
                samples = samples[:frames].copy()
                fade = min(frames, max(SAMPLE_RATE//50, int((end - LOOP_PREVIEW)*SAMPLE_RATE)))
                samples[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
        start = int(part.start*SAMPLE_RATE)
        near[index] = (start, samples, from_db(part.gain))
        far[index] = from_db(part.gain + volume_at(part.layer.curve, distance))
        length = max(length, start + len(samples))
    length = min(length, int(LONGEST_MIX*SAMPLE_RATE))
    close, result = np.zeros((length, 2), np.float32), np.zeros((length, 2), np.float32)
    for index, (start, samples, volume) in near.items():
        if start >= length:
            continue
        samples = samples[:length - start]
        close[start:start+len(samples)] += samples*volume
        result[start:start+len(samples)] += samples*far[index]
    peak = float(np.abs(close).max()) if length else 0.0
    if peak > 0:
        result *= 0.9/peak
    return AudioClip(result, SAMPLE_RATE)


class SoundEventWindow:

    def __init__(self, parent, window):
        self.window = window
        self.frame = ttk.Frame(parent)
        self.event: SoundEvent | None = None
        self.layers: dict[str, Layer] = {}
        self.unticked: set[str] = set()
        self.levels: dict[str, float] = {}
        self.choices: dict[int, int] = {}
        self.work_id = 0
        self.play_id = 0

        self.title_label = ttk.Label(self.frame, font=("Segoe UI", 14, "bold"), anchor="w", wraplength=480)
        self.title_label.pack(fill="x", pady=(2, 0))
        self.facts_label = ttk.Label(self.frame, anchor="w", justify="left", wraplength=480)
        self.facts_label.pack(fill="x", pady=(0, 8))
        self.frame.bind("<Configure>", self.resized)

        play_frame = ttk.Frame(self.frame)
        play_frame.pack(fill="x")
        self.play_button = ttk.Button(play_frame, text=PLAY_TEXT, style="Accent.TButton", command=self.play)
        self.play_button.pack(side="left")
        Tooltip(self.play_button, "Mixes all ticked layers with the volumes of the game and picks a variation of each, like the game does. "
                                  "Echo and other effects are left out.")
        self.distance_frame = ttk.Frame(play_frame)
        self.distance_label = ttk.Label(self.distance_frame, text="", width=16, anchor="e")
        self.distance_label.pack(side="right")
        self.distance_var = tkinter.DoubleVar(self.frame, 0.0)
        self.distance_scale = ttk.Scale(self.distance_frame, from_=0, to=100, variable=self.distance_var, command=self.distance_changed)
        self.distance_scale.pack(side="left", fill="x", expand=True)
        self.distance_scale.bind("<ButtonRelease-1>", lambda event: self.play_again())
        Tooltip(self.distance_scale, "How far away the listener is")

        self.switch_frame = ttk.Frame(self.frame)

        ttk.Label(self.frame, text="Layers, they play at the same time. Untick one to leave it out:").pack(anchor="w", pady=(12, 2))
        table_frame = ttk.Frame(self.frame)
        table_frame.pack(fill="x")
        columns = ("level", "reach", "count", "when")
        self.table = ttk.Treeview(table_frame, columns=columns, height=4, selectmode="browse")
        for column, text, width, anchor in (("#0", "Layer", 130, "w"), ("level", "Loudness", 122, "w"), ("reach", "Heard up to", 85, "e"),
                                            ("count", "Sounds", 60, "e"), ("when", "Note", 95, "w")):
            self.table.heading(column, text=text)
            self.table.column(column, width=width, minwidth=40, anchor=anchor, stretch=column in ("#0", "when"))
        scroll_bar = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll_bar.set)
        scroll_bar.pack(side="right", fill="y")
        self.table.pack(side="left", fill="x", expand=True)
        self.table.bind("<Button-1>", self.clicked)
        self.table.bind("<Double-Button-1>", self.double_clicked)
        self.table.bind("<space>", lambda event: self.toggle(self.table.focus()))
        Tooltip(self.table, "The loudest layer is the one you hear most. Double click a layer to hear it alone.")

        tick_frame = ttk.Frame(self.frame)
        tick_frame.pack(fill="x", pady=(6, 0))
        ttk.Button(tick_frame, text="Tick all", command=lambda: self.tick(True)).pack(side="left")
        ttk.Button(tick_frame, text="Tick none", command=lambda: self.tick(False)).pack(side="left", padx=6)
        self.show_button = ttk.Button(tick_frame, text="Show in the list", command=self.show_layer)
        self.show_button.pack(side="left")
        Tooltip(self.show_button, "Go to the sounds of the selected layer")

        action_frame = ttk.Frame(self.frame)
        action_frame.pack(fill="x", pady=(14, 0))
        self.replace_button = ttk.Button(action_frame, text="Replace ticked...", style="Accent.TButton", command=self.replace)
        self.replace_button.pack(side="left")
        Tooltip(self.replace_button, "Use your own sounds for all variations of the ticked layers. Several files take turns.")
        self.silence_button = ttk.Button(action_frame, text="Silence ticked", command=self.silence)
        self.silence_button.pack(side="left", padx=6)
        Tooltip(self.silence_button, "Makes the ticked layers silent in your mod, so the original doesn't play along with your sound")
        self.revert_button = ttk.Button(action_frame, text="Undo changes", command=self.revert)
        self.revert_button.pack(side="left")

        self.related_label = ttk.Label(self.frame, justify="left", wraplength=480)
        self.related_label.pack(fill="x", pady=(14, 0))

        self.shared_frame = ttk.Frame(self.frame)
        self.shared_label = ttk.Label(self.shared_frame, justify="left", wraplength=480,
                                      text="Not all you hear while a gun fires is in here. The echo of the shots (wep_reflection), the falling shells "
                                           "(surface_casing) and the bullet hits belong to all guns, and are in another sound bank.")
        self.shared_label.pack(fill="x")
        ttk.Button(self.shared_frame, text="Open the shared gun sounds", command=self.window.open_shared_weapon_sounds).pack(anchor="w", pady=(6, 0))

    def resized(self, event):
        if event.widget is self.frame:
            for label in (self.title_label, self.facts_label, self.related_label, self.shared_label):
                label.configure(wraplength=max(200, event.width - 10))

    # --- showing an event

    def set_event(self, event: SoundEvent):
        if self.event is None or self.event.id != event.id:
            self.unticked = set()
            self.choices = {}
            self.distance_var.set(0.0)
        self.event = event
        self.title_label.configure(text=event.name)
        self.levels = {}
        self.table.delete(*self.table.get_children())
        self.layers = {}
        # Those for other cases last
        for index, layer in enumerate(sorted(event.layers, key=lambda layer: not layer.is_active({}))):
            key = f"layer{index}"
            self.layers[key] = layer
            when = layer.describe_conditions(short=True)
            if layer.loops:
                when = f"{when}, loops" if when else "loops"
            self.table.insert("", "end", iid=key, values=("...", f"{layer.reach:g} m" if layer.reach else "everywhere", len(layer.sources), when))
            self.show_row(key)
        self.table.configure(height=max(1, min(9, len(self.layers))))

        facts = []
        active = sum(layer.is_active(self.choices) for layer in event.layers)
        if event.layers:
            facts.append("one sound" if active == 1 else f"{active} sounds at the same time")
            facts.append(f"{len(event.sources)} files in it")
        if event.loops:
            facts.append("goes on until another event ends it")
        if event.reach:
            facts.append(f"heard up to {event.reach:g} m")
        elif event.layers:
            facts.append("just as loud at any distance")
        self.facts_label.configure(text="   \u00b7   ".join(facts))

        self.distance_frame.pack_forget()
        if event.reach:
            self.distance_scale.configure(to=event.reach)
            self.distance_frame.pack(side="left", fill="x", expand=True, padx=(12, 0))
            self.distance_changed()
        self.show_switches()
        self.show_related()
        state = ["!disabled"] if event.layers else ["disabled"]
        for button in (self.play_button, self.replace_button, self.silence_button, self.revert_button, self.show_button):
            button.state(state)
        self.work_id += 1
        self.frame.after(120, self.measure, self.work_id)

    def reload(self):
        """
        The sounds may have changed
        """
        if self.event is not None and self.frame.winfo_ismapped():
            self.work_id += 1
            self.frame.after(120, self.measure, self.work_id)

    def show_switches(self):
        for child in self.switch_frame.winfo_children():
            child.destroy()
        self.switch_frame.pack_forget()
        switches = self.event.switches()
        if not switches:
            return
        for row, (group, values) in enumerate(list(switches.items())[:4]):
            ttk.Label(self.switch_frame, text=readable(name_of(group) or f"Switch {group}")).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)
            texts = [readable(name_of(value) or str(value)) for value in values]
            box = ttk.Combobox(self.switch_frame, state="readonly", values=texts, width=26)
            chosen = self.choices.get(group, self.event.bank.default_value(group))
            box.set(texts[values.index(chosen)] if chosen in values else "")
            box.grid(row=row, column=1, sticky="w", pady=2)
            box.bind("<<ComboboxSelected>>", lambda event, group=group, values=values, box=box: self.choose(group, values[box.current()]))
        self.switch_frame.pack(fill="x", pady=(8, 0), after=self.play_button.master)

    def show_related(self):
        lines = []
        event, bank = self.event, self.event.bank
        ending = bank.ending_of(event) if event.loops else None
        if ending is not None:
            lines.append(f"Ended by {ending.name}. Playing it here also plays that ending.")
        stopped = [other.name for other in bank.events if other is not event and other.loops
                   and any(parent.get_id() in event.stops for layer in other.layers if layer.loops for parent in bank.parents(layer.entry))]
        if stopped:
            lines.append(f"Ends {', '.join(stopped[:3])}" + (f" and {len(stopped) - 3} more." if len(stopped) > 3 else "."))
        self.related_label.configure(text="\n".join(lines))
        self.shared_frame.pack_forget()
        if is_gunfire(event.name):
            self.shared_frame.pack(fill="x", pady=(14, 0))

    def choose(self, group: int, value: int):
        self.choices[group] = value
        for key in self.layers:
            self.show_row(key)
        self.play_again()

    def is_used(self, key: str) -> bool:
        return key not in self.unticked and self.layers[key].is_active(self.choices)

    def show_row(self, key: str):
        layer = self.layers[key]
        self.table.item(key, text=f"{UNTICKED if key in self.unticked else TICKED}  {layer.id}")
        if not layer.is_active(self.choices):
            self.table.set(key, "level", "not now")
        elif key in self.levels:
            distance = self.distance_var.get()
            levels = {other: self.levels[other] + volume_at(self.layers[other].curve, distance) for other in self.levels
                      if self.layers[other].is_active(self.choices)}
            loudest = max(levels.values())
            difference = levels[key] - loudest
            if self.levels[key] <= SILENCE_DB or levels[key] <= INAUDIBLE_DB:
                text = "silent"
            elif difference > -0.5:
                text = "\u2588"*5 + " loudest"
            else:
                text = "\u2588"*max(1, round(5 + difference/6)) + f" {difference:.0f} dB"
            self.table.set(key, "level", text)

    def measure(self, work_id: int):
        """
        How loud each layer is: that of its first sound and what the game adds
        """
        if work_id != self.work_id or self.event is None:
            return
        layers = dict(self.layers)
        clips = self.window.clip_cache

        def work():
            for key, layer in layers.items():
                if work_id != self.work_id:
                    return
                clip = clips.get(layer.sources[0])
                level = clip.loudness() if clip is not None else SILENCE_DB
                level = level + layer.gain if level > SILENCE_DB else SILENCE_DB
                self.window.ui_queue.call(self.measured, work_id, key, level)

        threading.Thread(target=work, daemon=True).start()

    def measured(self, work_id: int, key: str, level: float):
        if work_id != self.work_id:
            return
        self.levels[key] = level
        if len(self.levels) == len(self.layers) or len(self.levels) % 8 == 0:
            for known in self.levels:
                self.show_row(known)

    # --- the table

    def clicked(self, event):
        item = self.table.identify_row(event.y)
        if item and self.table.identify_column(event.x) == "#0" and event.x < 40:
            self.toggle(item)

    def double_clicked(self, event):
        item = self.table.identify_row(event.y)
        if item and not (self.table.identify_column(event.x) == "#0" and event.x < 40):
            self.play([self.layers[item]])
        return "break"

    def toggle(self, key: str):
        if key in self.layers:
            self.unticked ^= {key}
            self.show_row(key)

    def tick(self, ticked: bool):
        self.unticked = set() if ticked else set(self.layers)
        for key in self.layers:
            self.show_row(key)

    def show_layer(self):
        key = self.table.focus() or next(iter(self.layers), "")
        if key:
            self.window.show_in_tree(self.event, self.layers[key])

    # --- playing

    def distance_changed(self, _=None):
        self.distance_label.configure(text=f"from {self.distance_var.get():.0f} m away")
        for key in self.levels:
            self.show_row(key)

    def play_again(self):
        if self.window.audio_player.is_playing(self.sound_id):
            self.play()

    @property
    def sound_id(self) -> str:
        return f"event {self.event.id}"

    def play(self, layers: list[Layer] | None = None):
        if self.event is None or not self.event.layers:
            return
        event, choices, distance = self.event, dict(self.choices), self.distance_var.get()
        name = event.name
        if layers is None:
            left_out = {(self.layers[key].id, self.layers[key].conditions) for key in self.unticked}
            if len(left_out) == len(self.layers):
                return
            if left_out:
                name += f" without {len(left_out)} layer{'s' if len(left_out) != 1 else ''}"
        else:
            left_out = set()
            name = f"{layers[0].id} in {event.name}"
            choices.update(dict(layers[0].conditions))
        clips = self.window.clip_cache
        self.play_id += 1
        play_id, sound_id = self.play_id, self.sound_id
        self.play_button.state(["disabled"])
        self.play_button.configure(text="Mixing...")

        def length_of(source_id):
            clip = clips.get(source_id)
            return clip.duration if clip is not None else 0.0

        def work():
            mix = None
            try:
                parts = event.bank.arrange(event, length_of, layers, choices, with_ending=layers is None)
                mix = mix_parts([part for part in parts if (part.layer.id, part.layer.conditions) not in left_out], clips.get, distance)
            except Exception:
                logger.exception(f"Playing {event.name}")
            self.window.ui_queue.call(self.mixed, play_id, sound_id, mix, name)

        threading.Thread(target=work, daemon=True).start()

    def mixed(self, play_id: int, sound_id: str, mix: AudioClip | None, name: str):
        if play_id != self.play_id:
            return
        self.play_button.state(["!disabled"])
        self.play_button.configure(text=PLAY_TEXT)
        if mix is None or not mix.frames:
            self.window.show_message("Play", "This event has no sound that can be played here.")
        else:
            self.window.play_clip(sound_id, mix, name)

    # --- changing

    def ticked_sources(self) -> list[int]:
        return list(dict.fromkeys(source for key, layer in self.layers.items() if key not in self.unticked for source in layer.sources))

    def replace(self):
        sources = self.ticked_sources()
        if sources and self.window.confirm_shared([self.event], sources):
            self.window.targeted_import(sources)

    def silence(self):
        sources = self.ticked_sources()
        if sources and self.window.confirm_shared([self.event], sources):
            self.window.silence_sounds(sources)

    def revert(self):
        self.window.revert_sounds(self.ticked_sources())
