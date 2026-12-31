"""
Tests of the tracing from events to sounds, on a small hand-made sound bank
"""
import random
import struct
import unittest

from types import SimpleNamespace as Fake

import numpy as np

import sound_events
from audio_clip import AudioClip
from const import VORBIS
from event_panel import ClipCache, is_gunfire, mix_parts
from sound_events import BankEvents, distance_curve, name_of, sound_rows, volume_at, wwise_id


class Hierarchy140:

    def __init__(self, entries):
        self.entries = {entry.get_id(): entry for entry in entries}
        self.events = [entry for entry in entries if entry.hierarchy_type == sound_events.EVENT]


class Hierarchy154:

    def __init__(self, entries):
        self.entries = {entry.get_id(): entry for entry in entries}
        self.events = [entry for entry in entries if entry.hierarchy_type == sound_events.EVENT]


def make(kind, entry_id, parent=0, properties=None, positioning=b"\x00", **fields):
    properties = properties or {}
    bundle = Fake(pIDs=list(properties), pValues=[struct.pack("<i" if isinstance(value, int) else "<f", value) for value in properties.values()])
    entry = Fake(hierarchy_type=kind, propBundle=bundle, get_id=lambda: entry_id, get_parent_id=lambda: parent, **fields)
    if kind not in (sound_events.EVENT, sound_events.ACTION, sound_events.ATTENUATION):
        entry.baseParam = Fake(propBundle=bundle, rangePropBundle=Fake(pIDs=[], rangedValues=[]), positioningParamData=positioning)
    return entry


def sound(entry_id, parent, source, **properties):
    return make(sound_events.SOUND, entry_id, parent, properties.get("properties"), sources=[Fake(plugin_id=VORBIS, source_id=source)])


def sequence(entry_id, parent, children, properties=None, flags=0, loop=1, mode=0, positioning=b"\x00"):
    return make(sound_events.SEQUENCE, entry_id, parent, properties, positioning, children=Fake(children=children),
                playListItems=[Fake(ulPlayID=child, weight=50000) for child in children],
                playListSetting=Fake(byBitVectorPlayList=flags, sLoopCount=loop, eMode=mode, eTransitionMode=0, fTransitionTime=0.0))


def action(entry_id, kind, target, properties=None):
    return make(sound_events.ACTION, entry_id, properties=properties, ulActionType=kind, idExt=target)


def event(name, *actions):
    return make(sound_events.EVENT, wwise_id(name), ulActionIDs=list(actions))


def attenuation(entry_id, cone=False):
    points = [(0.0, 0.0), (100.0, -0.5), (200.0, -1.0)]
    data = bytes([0, cone]) + bytes(20*cone) + bytes(19) + bytes([1]) + struct.pack("<BH", 2, len(points))
    data += b"".join(struct.pack("<ffI", *point, 4) for point in points)
    return make(sound_events.ATTENUATION, entry_id, misc=data)


FIRE, STOP, DRAW = "minigun_loop_fire_start", "minigun_loop_fire_stop", "support_minigun_draw"
ARMOR, LIGHT, HEAVY = wwise_id("avatar_armor_weight"), wwise_id("light"), wwise_id("heavy")


def make_events() -> BankEvents:
    entries = [
        event(FIRE, 1, 2), action(1, 0x403, 10), action(2, 0x403, 20, {sound_events.DELAY_TIME: 500}),
        sequence(10, 5, [11, 12], {sound_events.VOLUME: -6.0, sound_events.ATTENUATION_ID: 90}, positioning=b"\x03\x08"),
        sound(11, 10, 111, properties={sound_events.LOOP: 0}), sound(12, 10, 112, properties={sound_events.LOOP: 0}),
        sequence(20, 5, [21, 22], flags=0b1000, mode=1), sound(21, 20, 121), sound(22, 20, 122),
        make(sound_events.BLEND, 5, properties={sound_events.MAKE_UP_GAIN: 2.0}, children=Fake(children=[10, 20])),
        event(STOP, 3, 4), action(3, 0x103, 10, {sound_events.TRANSITION_TIME: 1000}), action(4, 0x403, 30), sound(30, 0, 130),
        event(DRAW, 6), action(6, 0x403, 40),
        make(sound_events.SWITCH, 40, ulGroupID=ARMOR, ulDefaultSwitch=LIGHT, children=Fake(children=[41, 42]),
             switchGroups=[Fake(ulSwitchID=LIGHT, nodeList=[41]), Fake(ulSwitchID=HEAVY, nodeList=[42, 777])]),
        sound(41, 40, 141), sound(42, 40, 111),
        event("nothing_in_it", 99), attenuation(90),
    ]
    return BankEvents(Fake(hierarchy=Hierarchy154(entries)))


class TestNames(unittest.TestCase):

    def test_id_is_the_one_of_wwise(self):
        self.assertEqual(wwise_id("Play"), wwise_id("play"))
        self.assertEqual(wwise_id(""), 2166136261)
        self.assertEqual(wwise_id("a"), 0x050c5d7e)

    def test_names_are_included(self):
        self.assertGreater(len(sound_events.load_names()), 18000)
        self.assertEqual(name_of(wwise_id(FIRE)), FIRE)
        self.assertEqual(name_of(1), "")

    def test_missing_file(self):
        with self.assertLogs(level="ERROR"):
            self.assertEqual(sound_events.load_names("/nowhere/names.txt"), {})


class TestDistance(unittest.TestCase):

    def test_curve(self):
        for cone in (False, True):
            curve = distance_curve(attenuation(1, cone))
            self.assertEqual(curve, [(0.0, 1.0), (100.0, 0.5), (200.0, 0.0)])
        self.assertAlmostEqual(volume_at(curve, 0), 0)
        self.assertAlmostEqual(volume_at(curve, 100), -6.02, 2)
        self.assertAlmostEqual(volume_at(curve, 50), -2.5, 2)
        self.assertEqual(volume_at(curve, 500), sound_events.INAUDIBLE_DB)
        self.assertEqual(volume_at([], 500), 0)


class TestTracing(unittest.TestCase):

    def setUp(self):
        self.bank = make_events()
        self.events = {event.name: event for event in self.bank.events}

    def test_layers(self):
        self.assertEqual(set(self.events), {FIRE, STOP, DRAW})
        fire = self.events[FIRE]
        self.assertEqual([layer.id for layer in fire.layers], [10, 20])
        self.assertEqual(fire.sources, [111, 112, 121, 122])
        self.assertEqual([layer.gain for layer in fire.layers], [-4, 2])
        self.assertEqual([layer.reach for layer in fire.layers], [200, 0])
        self.assertEqual([layer.loops for layer in fire.layers], [True, False])
        self.assertEqual(fire.describe(), "2 layers, loops, 200 m")

    def test_uses_of_a_sound(self):
        self.assertEqual([(event.name, layer.id) for event, layer in self.bank.by_source[111]], [(FIRE, 10), (DRAW, 42)])
        self.assertEqual([event.name for event in self.bank.by_entry[20]], [FIRE])

    def test_switch(self):
        draw = self.events[DRAW]
        self.assertEqual(draw.switches(), {ARMOR: [LIGHT, HEAVY]})
        self.assertEqual(draw.describe(), "1 layer")
        self.assertEqual([layer.is_active({}) for layer in draw.layers], [True, False])
        self.assertEqual([layer.is_active({ARMOR: HEAVY}) for layer in draw.layers], [False, True])
        parts = self.bank.arrange(draw, lambda source: 1.0, choices={ARMOR: HEAVY})
        self.assertEqual([part.source_id for part in parts], [111])

    def test_ending(self):
        self.assertIs(self.bank.ending_of(self.events[FIRE]), self.events[STOP])
        self.assertIsNone(self.bank.ending_of(self.events[DRAW]))

    def test_playing(self):
        fire = self.events[FIRE]
        parts = self.bank.arrange(fire, lambda source: 1.0, rng=random.Random(1))
        by_layer = {layer: [part for part in parts if part.layer.id == layer] for layer in (10, 20, 30)}
        self.assertEqual(len(by_layer[10]), 1) # one of the variations, without end until the ending
        self.assertEqual((by_layer[10][0].loop, by_layer[10][0].end), (0, 6.0))
        self.assertAlmostEqual(by_layer[10][0].gain, -4)
        self.assertEqual([(part.source_id, part.start) for part in by_layer[20]], [(121, 0.5), (122, 1.5)]) # all, in order
        self.assertEqual([part.start for part in by_layer[30]], [5.0])
        self.assertEqual({part.layer.id for part in self.bank.arrange(fire, lambda source: 1.0, fire.layers[1:])}, {20})

    def test_variations_differ(self):
        chosen = {self.bank.arrange(self.events[FIRE], lambda source: 1.0, rng=random.Random(seed))[0].source_id for seed in range(20)}
        self.assertEqual(chosen, {111, 112})

    def test_loops_without_length_end(self):
        entries = [event(FIRE, 1), action(1, 0x403, 10), sequence(10, 0, [11], flags=0b1000, loop=0), sound(11, 10, 111)]
        bank = BankEvents(Fake(hierarchy=Hierarchy154(entries)))
        self.assertLessEqual(len(bank.arrange(bank.events[0], lambda source: 0.0)), sound_events.MOST_PLAYED_SOUNDS)

    def test_entries_that_contain_themselves(self):
        entries = [event(FIRE, 1), action(1, 0x403, 10), sequence(10, 11, [11]), sequence(11, 10, [10, 12]), sound(12, 11, 111)]
        bank = BankEvents(Fake(hierarchy=Hierarchy154(entries)))
        self.assertEqual(bank.events[0].sources, [111])
        bank.arrange(bank.events[0], lambda source: 1.0)

    def test_spreadsheet(self):
        rows = sound_rows(self.bank, "Bank", lambda source: "mine" if source == 112 else "", lambda source: 1.234)
        self.assertEqual(len(rows), 7)
        self.assertEqual([len(row) for row in rows], [len(sound_events.SOUND_ROWS_HEADER)]*7)
        self.assertIn(["Bank", FIRE, wwise_id(FIRE), 10, "", 112, "mine", 1.23, "yes", -4, 200], rows)

    def test_mix(self):
        fire = self.events[FIRE]
        tone = AudioClip(np.full((24000, 2), 0.5, np.float32), 48000)
        parts = self.bank.arrange(fire, lambda source: 0.5, fire.layers[:1])
        near, far = mix_parts(parts, lambda source: tone, 0), mix_parts(parts, lambda source: tone, 100)
        self.assertAlmostEqual(near.duration, 6.0, 2)
        self.assertAlmostEqual(float(np.abs(near.samples).max()), 0.9, 3)
        self.assertAlmostEqual(float(np.abs(far.samples).max()), 0.45, 3)
        self.assertEqual(mix_parts(parts, lambda source: None).frames, 0)

    def test_gunfire(self):
        self.assertTrue(is_gunfire("wep_hmg101_fire") and is_gunfire(FIRE))
        self.assertFalse(is_gunfire(DRAW) or is_gunfire("wep_foley_dry_fire_lmgs") or is_gunfire("wep_mg_reload_lid_open"))

    def test_cache_notices_changes(self):
        data = {1: b"broken"}
        cache = ClipCache(data.get)
        self.assertIsNone(cache.get(1))
        self.assertIsNone(cache.get(2))
        self.assertIs(cache.clips[1][0], data[1])


class TestOldBanks(unittest.TestCase):
    """
    Banks from before autumn 2025 have other property IDs and shorter attenuation objects
    """

    def test_properties(self):
        points = struct.pack("<ffI", 0.0, 0.0, 4) + struct.pack("<ffI", 80.0, -1.0, 4)
        falloff = make(sound_events.ATTENUATION, 90, misc=bytes(2) + bytes(7) + bytes([1]) + struct.pack("<BH", 2, 2) + points)
        entries = [event("old_fire", 5), action(5, sound_events.PLAY[0], 1, {0x0F: 1500, 0x11: 100.0}),
                   sequence(1, 0, [2], {0x00: -3.0, 0x06: 1.0, 0x07: 50.0, 0x46: 90}, positioning=b"\x03\x08"),
                   sound(2, 1, 77, properties={0x3A: 0}), falloff]
        layer = BankEvents(Fake(hierarchy=Hierarchy140(entries))).events[0].layers[0]
        self.assertEqual((layer.gain, layer.delay, layer.loops, layer.reach), (-2.0, 1.5, True, 80.0))

if __name__ == "__main__":
    unittest.main()
