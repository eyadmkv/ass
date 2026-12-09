# .ass

An audio format that makes your music sound worse and take up more space.

`ass` takes any file ffmpeg can read, crushes it to a mono, low-rate, low-bit,
telephone-band signal, and then stores that signal uncompressed at 96 kHz /
32-bit float. The crunch and the bloat come from the same design decision.

```
$ python3 ass.py encode song.mp3 song.ass
in     song.mp3                                   235.8 kB  0:10.00
out    song.ass                                     3.7 MB  0:10.00
ratio  15.90x larger than the source
nominal 96000 Hz / 32-bit float mono, uncompressed = 375.0 kB/s
crunch  normal: 8000 Hz / 7-bit dithered mono, 200-3400 Hz band
```

It is a real format, not a renamed WAV. There is a header with a version, a
magic number, the sample rate, the bit depth, the channel count, the payload
length and two CRC-32 checksums, and the decoder refuses anything that does not
add up. The full layout and the degradation chain are in [SPEC.md](SPEC.md).

## Install

Needs Python 3, `ffmpeg` on your PATH, and numpy.

```
pip install -r requirements.txt
```

## Use it

```
python3 ass.py encode in.mp3 out.ass          # any format ffmpeg reads
python3 ass.py decode out.ass out.wav
python3 ass.py info   out.ass
```

`decode` writes a 32-bit float WAV, or an mp3, flac, ogg, m4a or opus file if
you give it that extension.

### Profiles

The format has four settings, because one person's "crunchy" is another
person's "unlistenable".

| Profile | What it is | Sounds like |
|---|---|---|
| `mild` | 11025 Hz, 8-bit | a bad phone call you can still enjoy |
| `normal` | 8000 Hz, 7-bit | a 2005 ringtone |
| `heavy` | 8000 Hz, 6-bit | the same ringtone through a wall |
| `meltdown` | 8000 Hz, 4-bit | a fax machine remembering a song |

```
python3 ass.py encode in.mp3 out.ass --profile mild
python3 ass.py encode in.mp3 out.ass --profile heavy
```

Any individual setting can be overridden: `--bits`, `--rate`, `--highpass`,
`--lowpass`, `--dither`. Try `--bits 5` if you want to find the edge.

## The player

`player/index.html` is a single-file web player for `.ass` files. Drop a file on
it and it plays. Drop the original too and it will A/B them and show you exactly
how much bigger the `.ass` got.

It parses and checksums the header itself, so it rejects a corrupt file the same
way the CLI does.

```
cd ass-format
python3 -m http.server 8000
```

Then open <http://localhost:8000/player/>. The bundled demos load with one click
when it is served this way. Opening `player/index.html` directly still works for
your own files.

## Demo audio

Both sources are free to share. Encoded with the two ends of the range so you can
hear the difference between them.

| Source | Original | `mild` .ass | `heavy` .ass | Ratio |
|---|---|---|---|---|
| Bach, Goldberg Variations, Aria (piano) | 235.8 kB | 3.7 MB | 3.7 MB | 15.9x |
| "Cuddle up blues", 1922 78 rpm | 157.4 kB | 3.7 MB | 3.7 MB | 23.8x |

- **Bach** is Kimiko Ishizaka's Open Goldberg Variations, released under
  [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) by the Open
  Goldberg Project. Source: <https://archive.org/details/OpenGoldbergVariations>
- **Cuddle up blues** is from the Library of Congress National Jukebox, public
  domain (recorded 1922, protection ended under the Music Modernization Act).
  Source: <https://archive.org/details/loc-jukebox-189525-cuddle-up-blues>

Both demo clips are 10 seconds, re-encoded at 192 kbps mono/stereo MP3 so the
"before" file is a normal, honest listening copy.

`demo/listen/` holds the same four files as mp3, so you can play them anywhere
without the decoder.

Regenerate them all with:

```
./demo/make-demos.sh
```

## Why 8 kHz

Because that is what a phone line is, and the whole point is that the file is
named after what it sounds like.

## Licence

MIT for the code. The demo audio keeps its own licences, listed above.
