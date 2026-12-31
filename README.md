# Helldivers 2 Audio Modder

Change the sounds, music and texts of Helldivers 2. This is a fork of the
original [Audio Modder by RaidingForPants](https://github.com/RaidingForPants/hd2-audio-modder),
with a sound editor inside, a new look, and no need for Wwise or Audacity.

## Make your first sound mod

1. Download the zip from the releases page, unpack the **whole** folder and start `HD2 Audio Modder.exe`.
2. The first time, choose the folder of the game (`steamapps/common/Helldivers 2`).
3. Type the name of a weapon, vehicle or voice at the top left and choose it from the list.
4. Every line is something that happens in the game, like `minigun_loop_fire_start`. Double click
   it to hear it like in the game.
5. Click **Replace ticked** to use your own files for it, or open it to replace or edit one sound.
6. Click **Export mod**, and add the zip in your mod manager (Arsenal or HD2 Mod Manager).

The files of the game itself are never changed. To go on with a mod later, open its
zip with **Open a mod**.

## What it can do

- See what every sound is for: the events of the game with their names, the layers that play at the
  same time, the variations of each layer, how loud they are and how far they can be heard.
- Play an event like in the game, from any distance, and leave layers out to hear what each one does.
- Replace or silence all sounds of an event or of some of its layers at once.
- Save all of that as a spreadsheet (Tools menu).
- Use `.wav`, `.mp3`, `.ogg`, `.flac`, `.m4a` and `.wem` files directly, without Wwise.
- Edit sounds: cut, copy, paste, fade, volume, speed and pitch, reverse, radio voice, muffled,
  lay sounds over each other. With undo, zoom and the original drawn behind your version.
- Make a sound as loud as the original, in the editor or for every import (Options menu).
- Put several files on many sounds at once: select the sounds, right click, **Replace**, and choose
  all the files. They take turns.
- Give sounds your own names, which the search finds. They are kept in `sound_names.json`.
- Show only what you changed.
- Open the sounds of an old version of the game from a version archive (**File > Old Version of the
  Game**), and bring them back into today's game: old sounds, and the old volume of every layer.
- Find copies of your changed sounds in other sound banks, and change them too (Tools menu, or a tick
  when you export). Try it if you still hear the original sound in the game.
- Change the texts of the game, and export and import them as JSON.
- Change music tracks, their timing and volume, and videos (with the RAD Video Tools).
- Combine mods, and update old patches to the current version of the game (Tools menu).

The [mini tutorial for audio modding](https://docs.google.com/document/d/e/2PACX-1vT5mFXlk0iPGF-yoR3hMPrws3iPa4cY5O6PjzLcgz3Jj9vHUh5mYN1P1uWb6QiPA8K5rcvac929icV2/pub)
of the original explains more.

## How the sounds are organised

    minigun_loop_fire_start         event: something happens in the game
      Sequence 648564590            layer: all layers of an event play at the same time
        255236912.wem               variation: the game picks one of these every time
        419209776.wem

To replace a sound completely, change every variation of every layer that can be heard. Looping
events are ended by another event, which often has sounds of its own (`minigun_loop_fire_stop`).
What all guns have in common is in another sound bank, `weapons_superearth`: the echo of the shots
(`wep_reflection_...`), falling shells (`surface_casing_...`) and bullet hits.
The View menu also has the list by sequence and the plain list of sounds.

About one event in six has no known name yet, and is shown with its number.

## Old versions of the game

Some mods are about how a weapon used to sound. If you have a version archive (a folder with `index`
and `chunks` in it, which BuildArchiver makes), choose it once under **File > Old Version of the
Game**, then pick a date. The archive is only read. The search now lists what that version had.

- **Use in today's game** opens the same sounds in the installed game and makes them like they were.
  A sound that was replaced since then gets the old one back. If only the volume of a layer was
  changed, that is brought back. What the old version didn't have stays, or is silenced if you want.
- Layers that the game doesn't play anymore can't be added.
- Don't export a mod directly from an old version: it contains whole sound banks, which may not fit
  today's game. The program warns you before it does that.

`data/sound_banks.txt` and `data/sound_copies.txt` list the sound banks of the versions and the sounds
that several banks have in common. The scripts in `tools` make them.

## Keys

| Main window | | Sound editor | |
| --- | --- | --- | --- |
| Ctrl+O | Open an archive | Space | Play and stop |
| Ctrl+F | Search | Ctrl+Z, Ctrl+Y | Undo, redo |
| Ctrl+E | Export mod | Ctrl+X, C, V | Cut, copy, paste |
| Ctrl+S | Write only the patch files | Delete | Delete the selection |
| Ctrl+I | Import files named after their ID | Ctrl+A, Esc | Select everything, nothing |
| Ctrl+N | Start a new mod | Mouse wheel | Zoom, with Shift: scroll |

## Running the Python code

Python 3.10 or later with tkinter is needed, and on Linux and macOS also PortAudio
(`apt-get install python3-tk portaudio19-dev`, or `brew install portaudio`).

    python -m pip install -r requirements.txt
    python audio_modder.py

Two folders have to be next to the code:

- `vgmstream-win64`, `vgmstream-linux` or `vgmstream-macos`: the command line version from
  [vgmstream.org](https://vgmstream.org/).
- `wem-encoder`: the encoder that `third_party/wem-encoder/build.sh` builds, and
  `packed_codebooks_aoTuV_603.bin` from the same folder.

`python build.py` makes a release zip. The tests that don't need the game are
`python -m unittest tests/core_test.py tests/app_layer_test.py tests/audio_clip_test.py tests/import_test.py tests/interface_test.py tests/sound_events_test.py tests/versions_test.py`.

## Thanks

To RaidingForPants for making the tool, to everyone who worked on it, and to the people behind the
[Helldivers 2 Blender Addon](https://github.com/Boxofbiscuits97/HD2SDK-CommunityEdition) for some of its code.
You can support the original author on [Ko-fi](https://ko-fi.com/raidinforpants).
Everything else that is used is in [THIRD_PARTY.md](THIRD_PARTY.md).
