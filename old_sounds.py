"""
Brings the sounds of an old version of the game into the installed one.

A sound keeps its ID when the developers don't touch it. If they replace it, the
new one usually is in the same sequence of the same event, so the old sounds of
that sequence take turns there. Often only the volume of a sequence was changed
and not its sounds, so that is brought back too.
"""
import copy
import struct

from dataclasses import dataclass, field

from core import Mod
from sound_events import MAKE_UP_GAIN, SEQUENCE, SOUND, SoundEvent

AUDIBLE = -60.0 # dB. Quieter sequences are ones that the game turns up while it runs
SMALLEST_CHANGE = 0.1 # dB
LARGEST_BOOST = 12.0 # dB. More could come from another mix of the whole game, and be far too loud


@dataclass
class SavedSounds:
    archives: list[str] = field(default_factory=list) # names
    banks: dict[int, dict[int, set[int]]] = field(default_factory=dict) # bank -> event -> its sequences
    layers: dict[int, dict[int, list[int]]] = field(default_factory=dict) # bank -> sequence -> sounds
    sounds: dict[int, bytes] = field(default_factory=dict)
    volumes: dict[int, dict[int, float]] = field(default_factory=dict) # bank -> sequence -> dB
    chosen: dict[int, set[int]] | None = None # bank -> events, or everything


@dataclass
class Plan:
    replace: dict[int, int] = field(default_factory=dict) # sound of the installed game -> old one
    same: list[int] = field(default_factory=list)
    new: dict[str, list[int]] = field(default_factory=dict) # event -> its sounds that the old version has nothing for
    silence: list[int] = field(default_factory=list)
    gone: dict[str, int] = field(default_factory=dict) # event -> how many of its old sequences it doesn't play anymore
    volumes: dict[int, dict[int, float]] = field(default_factory=dict) # bank -> sequence -> change in dB
    limited: int = 0 # how many sequences were even louder in the old version


def audio_data(wem: bytes) -> bytes:
    """
    The sound itself. The other parts of the file differ between versions of Wwise.
    """
    position = 12
    while position + 8 <= len(wem):
        name, size = struct.unpack_from("<4sI", wem, position)
        if name == b"data":
            return wem[position + 8:position + 8 + size]
        position += 8 + size + size % 2
    return wem


def save_sounds(mod: Mod, events_of, chosen: dict[int, set[int]] | None = None) -> SavedSounds:
    """
    events_of: function that gives the BankEvents of a bank
    """
    saved = SavedSounds(list(mod.get_game_archives()), chosen=chosen)
    for bank_id, bank in mod.get_wwise_banks().items():
        if chosen is not None and bank_id not in chosen:
            continue
        events = saved.banks[bank_id] = {}
        layers = saved.layers[bank_id] = {}
        volumes = saved.volumes[bank_id] = {}
        for event in events_of(bank).events:
            events[event.id] = {layer.id for layer in event.layers}
            for layer in event.layers:
                layers[layer.id] = list(layer.sources)
                volumes[layer.id] = layer.gain
    needed = None if chosen is None else {source for bank_id in saved.banks for event in events_of(mod.get_wwise_banks()[bank_id]).events
                                          if event.id in chosen[bank_id] for source in event.sources}
    saved.sounds = {sound_id: bytes(data) for sound_id, sound in mod.get_audio_sources().items()
                    if (needed is None or sound_id in needed) and (data := sound.get_data())}
    return saved


def find_old_banks(saved: SavedSounds, mod: Mod, events_of) -> dict[int, int]:
    """
    Bank of the installed game -> the same one in the old version. Some were
    renamed, which gives them another ID, but not to their sequences.
    """
    banks = mod.get_wwise_banks()
    result = {bank_id: bank_id for bank_id in banks if bank_id in saved.banks}
    renamed = [bank_id for bank_id in saved.banks if bank_id not in banks]
    for bank_id, bank in banks.items():
        if bank_id in result or not renamed:
            continue
        layers = {layer.id for event in events_of(bank).events for layer in event.layers}
        best = max(renamed, key=lambda old: len(layers & saved.layers[old].keys()))
        if layers & saved.layers[best].keys():
            result[bank_id] = best
    return result


def _is_chosen(saved: SavedSounds, bank_id: int, event: SoundEvent) -> bool:
    return saved.chosen is None or event.id in saved.chosen.get(bank_id, ())


def make_plan(saved: SavedSounds, mod: Mod, events_of, silence_new: bool = False, with_volumes: bool = True) -> Plan:
    """
    silence_new: events that were in the old version only have their old sounds
    with_volumes: make the sequences as loud as they were
    """
    plan = Plan()
    current = mod.get_audio_sources()
    done: set[int] = set()

    def use(target: int, old: int):
        done.add(target)
        if audio_data(bytes(current[target].get_data())) == audio_data(saved.sounds[old]):
            plan.same.append(target)
        else:
            plan.replace[target] = old

    old_banks = find_old_banks(saved, mod, events_of)
    traced = [(old_bank, event) for bank_id, old_bank in old_banks.items()
              for event in events_of(mod.get_wwise_banks()[bank_id]).events if _is_chosen(saved, old_bank, event)]
    # First the sounds that still have their ID, which can be used in several places
    for _, event in traced:
        for source in event.sources:
            if source in saved.sounds and source in current and source not in done:
                use(source, source)
    left: dict[str, list[int]] = {}
    for bank_id, event in traced:
        for layer in event.layers:
            targets = [source for source in layer.sources if source in current and source not in done]
            old = [source for source in saved.layers[bank_id].get(layer.id, ()) if source in saved.sounds]
            for index, target in enumerate(dict.fromkeys(targets)):
                if old:
                    use(target, old[index % len(old)])
                else:
                    left.setdefault(event.name, []).append(target)
    for bank_id, event in traced:
        missing = [source for source in dict.fromkeys(left.get(event.name, ())) if source not in done]
        if missing:
            plan.new[event.name] = missing
            if silence_new and event.id in saved.banks[bank_id]:
                plan.silence += [source for source in missing if source not in plan.silence]
    for bank_id, event in traced:
        old_layers = {layer for layer in saved.banks[bank_id].get(event.id, ()) if saved.volumes[bank_id][layer] > AUDIBLE}
        gone = len([layer for layer in old_layers - {layer.id for layer in event.layers}
                    if not set(saved.layers[bank_id][layer]) <= set(event.sources)]) # voice lines got other IDs, but are still there
        if gone:
            plan.gone[event.name] = gone
    for bank_id, old_bank in old_banks.items() if with_volumes else ():
        for layer in (layer for event in events_of(mod.get_wwise_banks()[bank_id]).events if _is_chosen(saved, old_bank, event) for layer in event.layers):
            before = saved.volumes[old_bank].get(layer.id)
            if (before is not None and min(before, layer.gain) > AUDIBLE and abs(before - layer.gain) >= SMALLEST_CHANGE
                    and layer.entry.hierarchy_type in (SEQUENCE, SOUND)):
                plan.volumes.setdefault(bank_id, {})[layer.id] = min(before - layer.gain, LARGEST_BOOST)
    plan.limited = sum(change == LARGEST_BOOST for changes in plan.volumes.values() for change in changes.values())
    if saved.chosen is None:
        # Sounds that no event is known for
        for source in current:
            if source not in done and source in saved.sounds:
                use(source, source)
    return plan


def apply_plan(saved: SavedSounds, plan: Plan, mod: Mod):
    for target, old in plan.replace.items():
        mod.set_sound(saved.sounds[old], [target])
    if plan.silence:
        mod.silence_sounds(plan.silence)
    done = set()
    for bank_id, volumes in plan.volumes.items():
        for entry_id, change in volumes.items():
            entry = mod.get_wwise_bank(bank_id).hierarchy.get_entry(entry_id)
            if id(entry) not in done: # banks can share it
                done.add(id(entry))
                change_volume(entry, change)


def change_volume(entry, change: float):
    params = copy.deepcopy(entry.baseParam)
    props = params.propBundle
    if MAKE_UP_GAIN in props.pIDs:
        before, = struct.unpack("<f", props.pValues[props.pIDs.index(MAKE_UP_GAIN)])
        props.set_prop_value_float_by_pid(MAKE_UP_GAIN, before + change)
    else:
        props.add_prop_value_float(MAKE_UP_GAIN, change)
    entry.set_data(baseParam=params)


def describe(plan: Plan) -> str:
    """
    What happened, for the user
    """
    def count(number, text):
        return f"{number} sound{'' if number == 1 else 's'} {text}"

    lines = [count(len(plan.replace), "replaced by the old version.") if plan.replace else "No sound had to be replaced."]
    volumes = [change for changes in plan.volumes.values() for change in changes.values()]
    if volumes:
        lines.append(f"The volume of {len(volumes)} sequence{'' if len(volumes) == 1 else 's'} is like in the old version again "
                     f"({min(volumes):+.1f} to {max(volumes):+.1f} dB)."
                     + (f" {plan.limited} of them were even louder, but more than {LARGEST_BOOST:.0f} dB isn't added." if plan.limited else ""))
    if plan.same:
        lines.append(count(len(plan.same), "still the same as back then."))
    new = list(dict.fromkeys(source for sources in plan.new.values() for source in sources))
    kept = len(new) - len(plan.silence)
    if plan.silence:
        lines.append(count(len(plan.silence), "without an old version made silent."))
    if kept:
        names = [name for name, sources in plan.new.items() if any(source not in plan.silence for source in sources)]
        lines.append(count(kept, "didn't exist in the old version and stay as they are:") + "\n    " + "\n    ".join(names[:8])
                     + (f"\n    and {len(names) - 8} more events" if len(names) > 8 else ""))
    if plan.gone:
        names = list(plan.gone)
        lines.append("Today's game plays fewer sequences for these events than the old version, and they can't be added:\n    "
                     + "\n    ".join(f"{name}: {plan.gone[name]} missing" for name in names[:8]) + (f"\n    and {len(names) - 8} more events" if len(names) > 8 else ""))
    return "\n\n".join(lines)
