"""
What the sounds of a sound bank are for.

The game starts sounds by event ("minigun_loop_fire_start"). An event plays one
or more layers at the same time. A layer is a random sequence, of which one
variation is played, or a single sound. This follows that chain:

    event -> play action -> (switch, blend) -> sequence -> sound -> audio source
"""
import bisect
import math
import os
import random
import struct

from dataclasses import dataclass, field

from const import VORBIS
from env import DIR
from log import logger

EVENT_NAMES_PATH = os.path.join(DIR, "data", "event_names.txt")

PLAY = (0x0403, 0x0503) # play, play and continue
STOP = 0x0103

# Wwise property IDs of bank version 154
VOLUME, PITCH, MAKE_UP_GAIN, INITIAL_DELAY = 0x00, 0x01, 0x05, 0x22
DELAY_TIME, TRANSITION_TIME, PROBABILITY = 0x3A, 0x3B, 0x3C
LOOP, ATTENUATION_ID = 0x4A, 0x4B
# The same ones in the banks of the game before autumn 2025
PROPERTIES_140 = {VOLUME: 0x00, PITCH: 0x02, MAKE_UP_GAIN: 0x06, INITIAL_DELAY: 0x3B, DELAY_TIME: 0x0F, TRANSITION_TIME: 0x10,
                  PROBABILITY: 0x11, LOOP: 0x3A, ATTENUATION_ID: 0x46}
SOUND, ACTION, EVENT, SEQUENCE, SWITCH, BLEND = 0x02, 0x03, 0x04, 0x05, 0x06, 0x09
MUSIC_SEGMENT, MUSIC_TRACK, MUSIC_SWITCH, MUSIC_SEQUENCE, ATTENUATION = 0x0A, 0x0B, 0x0C, 0x0D, 0x0E

INAUDIBLE_DB = -96.0
LOOP_PREVIEW = 5.0 # seconds
SHORTEST_LOOP = 0.02
MOST_PLAYED_SOUNDS = 400

_names: dict[int, str] | None = None


def wwise_id(name: str) -> int:
    """
    The FNV-1 hash that Wwise makes of a name
    """
    value = 2166136261
    for byte in name.lower().encode("utf-8"):
        value = (value*16777619 & 0xFFFFFFFF) ^ byte
    return value


def load_names(path: str = EVENT_NAMES_PATH) -> dict[int, str]:
    try:
        with open(path, encoding="utf-8") as f:
            return {wwise_id(name): name for name in map(str.strip, f) if name and not name.startswith("#")}
    except OSError as e:
        logger.error(f"The names of the sound events could not be read: {e}")
        return {}


def name_of(entry_id: int) -> str:
    """
    The name behind an ID of the game, or "" if nobody found it yet
    """
    global _names
    if _names is None:
        _names = load_names()
    return _names.get(entry_id, "")


def distance_curve(attenuation, is_old: bool = False) -> list[tuple[float, float]]:
    """
    (distance in meters, volume from 0 to 1) of an attenuation object
    """
    data = bytes(attenuation.misc)
    position = 22 if data[1] & 1 else 2
    curve_index, = struct.unpack_from("<b", data, position)
    position += 7 if is_old else 19 # how many properties can have a curve
    count, position = data[position], position + 1
    if not 0 <= curve_index < count:
        return []
    for index in range(count):
        scaling, size = struct.unpack_from("<BH", data, position)
        position += 3
        if index == curve_index:
            points = [struct.unpack_from("<ff", data, position + 12*point) for point in range(size)]
            # Decibel curves are stored as the volume minus one
            return [(distance, max(0.0, min(1.0, 1 + value)) if scaling == 2 else 10**(min(value, 0)/20)) for distance, value in points]
        position += 12*size
    return []


def volume_at(curve: list[tuple[float, float]], distance: float) -> float:
    """
    How much quieter a sound is at a distance, in dB
    """
    if not curve:
        return 0.0
    index = bisect.bisect_right([point[0] for point in curve], distance)
    if index == 0:
        volume = curve[0][1]
    elif index == len(curve):
        volume = curve[-1][1]
    else:
        (start, first), (end, last) = curve[index - 1], curve[index]
        volume = first + (last - first)*(distance - start)/(end - start)
    return 20*math.log10(volume) if volume > 1e-5 else INAUDIBLE_DB


@dataclass
class Part:
    """
    One sound at one moment, while an event is played
    """
    layer: "Layer"
    source_id: int
    start: float
    gain: float
    pitch: float = 0.0 # cents
    loop: int = 1 # times, 0 is without end
    end: float | None = None # cut off here


@dataclass(eq=False)
class Layer:
    bank: "BankEvents"
    entry: object # the sequence, sound or music track
    conditions: tuple[tuple[int, int], ...] = () # (switch or state, value) that has to be set
    delay: float = 0.0 # of the play action
    probability: float = 100.0
    sources: list[int] = field(default_factory=list)

    @property
    def id(self) -> int:
        return self.entry.get_id()

    @property
    def is_sequence(self) -> bool:
        return self.entry.hierarchy_type == SEQUENCE

    @property
    def gain(self) -> float:
        """
        dB, from the sequence up to the root. The sounds in it can have some of their own.
        """
        return sum(self.bank.own_gain(entry) for entry in self.bank.parents(self.entry))

    @property
    def curve(self) -> list[tuple[float, float]]:
        return self.bank.curve(self.entry)

    @property
    def reach(self) -> float:
        """
        Meters, 0 if the distance makes no difference
        """
        curve = self.curve
        return curve[-1][0] if curve else 0.0

    @property
    def loops(self) -> bool:
        return self.bank.loops(self.entry)

    def describe_conditions(self, short: bool = False) -> str:
        if short:
            return ", ".join((name_of(value) or str(value)).replace("_", " ") for _, value in self.conditions)
        return ", ".join(f"{name_of(group) or group} = {name_of(value) or value}" for group, value in self.conditions)

    def is_active(self, choices: dict[int, int]) -> bool:
        return all(choices.get(group, self.bank.default_value(group)) == value for group, value in self.conditions)


@dataclass(eq=False)
class SoundEvent:
    bank: "BankEvents"
    entry: object
    layers: list[Layer] = field(default_factory=list)
    stops: dict[int, float] = field(default_factory=dict) # ID of what is stopped -> fade out in seconds

    @property
    def id(self) -> int:
        return self.entry.get_id()

    @property
    def name(self) -> str:
        return name_of(self.id) or f"Event {self.id}"

    @property
    def sources(self) -> list[int]:
        return list(dict.fromkeys(source for layer in self.layers for source in layer.sources))

    @property
    def reach(self) -> float:
        return max((layer.reach for layer in self.layers), default=0.0)

    @property
    def loops(self) -> bool:
        return any(layer.loops for layer in self.layers)

    def switches(self) -> dict[int, list[int]]:
        """
        What the event depends on: switch or state -> its values
        """
        result: dict[int, list[int]] = {}
        for layer in self.layers:
            for group, value in layer.conditions:
                values = result.setdefault(group, [])
                if value not in values:
                    values.append(value)
        return result

    def describe(self) -> str:
        switches = self.switches()
        if switches:
            at_once = len([layer for layer in self.layers if layer.is_active({})])
        else:
            at_once = len(self.layers)
        facts = [f"{at_once} layer{'s' if at_once != 1 else ''}"]
        if self.loops:
            facts.append("loops")
        if self.reach:
            facts.append(f"{self.reach:g} m")
        return ", ".join(facts)


class BankEvents:

    def __init__(self, bank):
        """
        bank: None gives an empty table
        """
        self.entries = bank.hierarchy.entries if bank is not None else {}
        self.is_old = bank is not None and type(bank.hierarchy).__name__.endswith("140")
        self.events: list[SoundEvent] = []
        self.by_source: dict[int, list[tuple[SoundEvent, Layer]]] = {}
        self.by_entry: dict[int, list[SoundEvent]] = {}
        self.defaults: dict[int, int] = {}
        for entry in (bank.hierarchy.events if bank is not None else ()):
            event = self._trace(entry)
            if event.layers or event.stops:
                self.events.append(event)
        self.events.sort(key=lambda event: (not name_of(event.id), event.name))
        for event in self.events:
            for layer in event.layers:
                for entry_id in {layer.id, *(entry.get_id() for entry in self.below(layer.entry) if entry.hierarchy_type == SEQUENCE)}:
                    users = self.by_entry.setdefault(entry_id, [])
                    if event not in users:
                        users.append(event)
                for source in layer.sources:
                    uses = self.by_source.setdefault(source, [])
                    if not any(user is event for user, _ in uses):
                        uses.append((event, layer))

    # --- reading the hierarchy

    def children(self, entry) -> list:
        if entry.hierarchy_type == MUSIC_SEGMENT:
            ids = entry.tracks
        elif hasattr(entry, "children"):
            ids = entry.children.children
        else:
            return []
        return [self.entries[child] for child in ids if child in self.entries]

    def below(self, entry, seen=None):
        """
        The entry and everything in it
        """
        seen = set() if seen is None else seen
        if entry.get_id() in seen:
            return
        seen.add(entry.get_id())
        yield entry
        for child in self.children(entry):
            yield from self.below(child, seen)

    def _sources(self, entry) -> list[int]:
        result = []
        for child in self.below(entry):
            for source in getattr(child, "sources", ()):
                if source.plugin_id == VORBIS and source.source_id not in result:
                    result.append(source.source_id)
        return result

    def _trace(self, entry) -> SoundEvent:
        event = SoundEvent(self, entry)
        for action_id in entry.ulActionIDs:
            action = self.entries.get(action_id)
            if action is None or action.hierarchy_type != ACTION:
                continue
            target = self.entries.get(action.idExt)
            if action.ulActionType == STOP:
                event.stops[action.idExt] = self._time(action, TRANSITION_TIME)
            elif action.ulActionType in PLAY and target is not None:
                probability = self._property(action.propBundle, PROBABILITY, 100.0)
                self._add_layers(event, target, (), self._time(action, DELAY_TIME), probability, set())
        return event

    def _time(self, action, property_id) -> float:
        return self._property(action.propBundle, property_id, 0, "<i")/1000

    def _add_layers(self, event, entry, conditions, delay, probability, seen):
        key = (entry.get_id(), conditions)
        if key in seen:
            return
        seen.add(key)
        if entry.hierarchy_type == SWITCH:
            self.defaults.setdefault(entry.ulGroupID, entry.ulDefaultSwitch)
            for group in entry.switchGroups:
                for node in group.nodeList:
                    if node in self.entries:
                        self._add_layers(event, self.entries[node], self._with(conditions, entry.ulGroupID, group.ulSwitchID), delay, probability, seen)
        elif entry.hierarchy_type in (BLEND, MUSIC_SEGMENT, MUSIC_SWITCH, MUSIC_SEQUENCE):
            for child in self.children(entry):
                self._add_layers(event, child, conditions, delay, probability, seen)
        elif entry.hierarchy_type in (SEQUENCE, SOUND, MUSIC_TRACK):
            sources = self._sources(entry)
            if sources:
                event.layers.append(Layer(self, entry, conditions, delay, probability, sources))

    @staticmethod
    def _with(conditions, group, value):
        return conditions if (group, value) in conditions else (*conditions, (group, value))

    def default_value(self, group: int) -> int:
        return self.defaults.get(group, 0)

    def parents(self, entry) -> list:
        """
        The entry itself and everything it is in
        """
        result = []
        while entry is not None and entry not in result:
            result.append(entry)
            entry = self.entries.get(entry.get_parent_id())
        return result

    def _property(self, bundle, property_id, default, kind="<f"):
        if self.is_old:
            property_id = PROPERTIES_140[property_id]
        for known_id, value in zip(bundle.pIDs, bundle.pValues):
            if known_id == property_id:
                return struct.unpack(kind, value)[0]
        return default

    def _own(self, entry, property_id, default=0.0, kind="<f"):
        params = getattr(entry, "baseParam", None)
        if params is None:
            return default
        return self._property(params.propBundle, property_id, default, kind)

    def _random(self, entry, property_id, rng) -> float:
        params = getattr(entry, "baseParam", None)
        if params is None:
            return 0.0
        if self.is_old:
            property_id = PROPERTIES_140[property_id]
        for known_id, (low, high) in zip(params.rangePropBundle.pIDs, params.rangePropBundle.rangedValues):
            if known_id == property_id:
                return rng.uniform(low, high)
        return 0.0

    def own_gain(self, entry) -> float:
        return self._own(entry, VOLUME) + self._own(entry, MAKE_UP_GAIN)

    def depends_on_distance(self, entry) -> bool:
        for parent in self.parents(entry):
            params = getattr(parent, "baseParam", None)
            data = bytes(params.positioningParamData) if params is not None else b""
            if data and data[0] & 0b01: # has its own settings
                break
        return len(data) > 1 and bool(data[0] & 0b10) and bool(data[1] & 0b1000)

    def curve(self, entry) -> list[tuple[float, float]]:
        if not self.depends_on_distance(entry):
            return []
        for parent in self.parents(entry):
            attenuation = self.entries.get(self._own(parent, ATTENUATION_ID, 0, "<I"))
            if attenuation is not None and attenuation.hierarchy_type == ATTENUATION:
                try:
                    return distance_curve(attenuation, self.is_old)
                except (struct.error, IndexError):
                    return []
        return []

    def loops(self, entry) -> bool:
        for child in self.below(entry):
            if child.hierarchy_type == SOUND and self._own(child, LOOP, 1, "<i") == 0:
                return True
            if child.hierarchy_type == SEQUENCE and self.is_continuous(child) and child.playListSetting.sLoopCount == 0:
                return True
        return False

    @staticmethod
    def is_continuous(sequence) -> bool:
        """
        Plays all of its sounds, and not only one of them
        """
        return bool(sequence.playListSetting.byBitVectorPlayList & 0b1000)

    # --- playing

    def ending_of(self, event: SoundEvent) -> SoundEvent | None:
        """
        The event that ends the loops of this one
        """
        targets = {parent.get_id() for layer in event.layers if layer.loops for parent in self.parents(layer.entry)}
        candidates = [other for other in self.events if other is not event and targets & set(other.stops)]
        if not candidates:
            return None
        def similarity(other):
            return (other.name == event.name.replace("start", "stop"), len(os.path.commonprefix([other.name, event.name])),
                    len(targets & set(other.stops)))
        return max(candidates, key=similarity)

    def arrange(self, event: SoundEvent, length_of, layers: list[Layer] | None = None, choices: dict[int, int] | None = None,
                rng: random.Random | None = None, with_ending: bool = True) -> list[Part]:
        """
        Which sounds play when, for one time that the event happens

        length_of: function that gives the seconds of a source
        layers: only these ones, including those of the ending
        choices: values of switches, instead of the usual ones
        """
        rng = rng or random.Random()
        choices = choices or {}
        parts: list[Part] = []
        for layer in event.layers:
            if layer.is_active(choices) and rng.uniform(0, 100) < layer.probability:
                self._arrange(layer, layer.entry, layer.delay, layer.gain - self.own_gain(layer.entry), 0.0, length_of, rng, parts)
        ending = self.ending_of(event) if with_ending and event.loops else None
        if ending is not None:
            for part in parts:
                fade = [ending.stops[parent.get_id()] for parent in self.parents(part.layer.entry) if parent.get_id() in ending.stops]
                if fade:
                    part.end = LOOP_PREVIEW + min(max(fade), 2.0)
            parts = [part for part in parts if part.end is None or part.start < part.end]
            for layer in ending.layers:
                if layer.is_active(choices) and rng.uniform(0, 100) < layer.probability:
                    self._arrange(layer, layer.entry, LOOP_PREVIEW + layer.delay, layer.gain - self.own_gain(layer.entry), 0.0, length_of, rng, parts)
        if layers is not None:
            wanted = {(layer.id, layer.conditions) for layer in layers}
            parts = [part for part in parts if (part.layer.id, part.layer.conditions) in wanted]
        return parts

    def _arrange(self, layer, entry, start, gain, pitch, length_of, rng, parts, depth=0) -> float:
        """
        Returns when the entry ends
        """
        if depth > 16 or len(parts) >= MOST_PLAYED_SOUNDS:
            return start
        start += max(0.0, self._own(entry, INITIAL_DELAY) + self._random(entry, INITIAL_DELAY, rng))
        gain += self.own_gain(entry) + self._random(entry, MAKE_UP_GAIN, rng) + self._random(entry, VOLUME, rng)
        pitch += self._own(entry, PITCH) + self._random(entry, PITCH, rng)
        if entry.hierarchy_type in (SOUND, MUSIC_TRACK):
            end = start
            for source in entry.sources:
                if source.plugin_id != VORBIS:
                    continue
                loop = self._own(entry, LOOP, 1, "<i")
                parts.append(Part(layer, source.source_id, start, gain, pitch, loop))
                end = max(end, start + length_of(source.source_id)/2**(pitch/1200)*max(loop, 1))
            return end
        children = self.children(entry)
        if entry.hierarchy_type == SWITCH:
            nodes = next((group.nodeList for group in entry.switchGroups if group.ulSwitchID == entry.ulDefaultSwitch), [])
            children = [child for child in children if child.get_id() in nodes]
        elif entry.hierarchy_type == SEQUENCE:
            return self._arrange_sequence(layer, entry, children, start, gain, pitch, length_of, rng, parts, depth)
        return max([start] + [self._arrange(layer, child, start, gain, pitch, length_of, rng, parts, depth + 1) for child in children])

    def _arrange_sequence(self, layer, entry, children, start, gain, pitch, length_of, rng, parts, depth) -> float:
        weights = {item.ulPlayID: max(item.weight, 0) for item in entry.playListItems}
        in_order = [self.entries[item.ulPlayID] for item in entry.playListItems if item.ulPlayID in self.entries] or children
        if not in_order:
            return start
        settings = entry.playListSetting
        is_random = settings.eMode == 0
        if not self.is_continuous(entry):
            if is_random and any(weights.values()):
                child = rng.choices(in_order, [weights.get(child.get_id(), 0) for child in in_order])[0]
            else:
                child = in_order[0]
            return self._arrange(layer, child, start, gain, pitch, length_of, rng, parts, depth + 1)
        end = start
        rounds = 0
        while rounds < max(settings.sLoopCount, 1) or (settings.sLoopCount == 0 and start < LOOP_PREVIEW):
            rounds += 1
            before = start
            for child in rng.sample(in_order, len(in_order)) if is_random else in_order:
                if (settings.sLoopCount == 0 or rounds > 1) and start >= LOOP_PREVIEW or len(parts) >= MOST_PLAYED_SOUNDS:
                    break
                end = self._arrange(layer, child, start, gain, pitch, length_of, rng, parts, depth + 1)
                transition = max(0.0, settings.fTransitionTime/1000)
                if settings.eTransitionMode in (1, 2): # crossfade
                    start = max(start + SHORTEST_LOOP, end - transition)
                elif settings.eTransitionMode == 3: # pause
                    start = end + transition
                elif settings.eTransitionMode == 5: # one after the other, however long they are
                    start += max(SHORTEST_LOOP, transition)
                else:
                    start = end
            if start - before < SHORTEST_LOOP:
                break # nothing that takes time
        return end


def sound_rows(events: BankEvents, bank_name: str, name_of_sound, length_of) -> list[list]:
    """
    A table of a sound bank for a spreadsheet, one line per event, layer and sound
    """
    rows = []
    for event in events.events:
        for layer in event.layers:
            for source in layer.sources:
                rows.append([bank_name, event.name, event.id, layer.id if layer.is_sequence else "", layer.describe_conditions(), source,
                             name_of_sound(source), round(length_of(source), 2), "yes" if layer.loops else "", round(layer.gain, 1), layer.reach or ""])
    return rows


SOUND_ROWS_HEADER = ["sound bank", "event", "event ID", "sequence", "only when", "sound", "your name", "seconds", "loops", "volume (dB)", "heard up to (m)"]
