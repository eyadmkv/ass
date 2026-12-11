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
crunch  heavy: 8000 Hz / 6-bit dithered mono, 200-3000 Hz band
```

## Profiles

How hard it crushes is a choice, not a default. Pick one with `--profile`:

| Profile | Setting | Sounds like | Still recognisable |
|---|---|---|---|
| `mild` | 11025 Hz, 8-bit, 150-3400 Hz | a bad phone call you can still enjoy | 0.89 / 0.95 |
| `normal` | 8000 Hz, 7-bit, 200-3400 Hz | a 2005 ringtone | 0.78 / 0.92 |
| `heavy` | 8000 Hz, 6-bit, 200-3000 Hz | the same ringtone through a wall | 0.74 / 0.89 |
| `meltdown` | 8000 Hz, 4-bit, 200-2600 Hz | a fax machine remembering a song | 0.49 / 0.82 |

```
python3 ass.py encode in.mp3 out.ass --profile mild
python3 ass.py encode in.mp3 out.ass --profile heavy
```

The last column is the correlation of log-magnitude spectra against the source
between 80 and 3400 Hz, a rough "can you still tell what this is" score: solo
piano first (the hard case, wide dynamic range), then a 1922 blues record (the
easy case, steady level and a beat). 1.0 would be untouched. `meltdown` is
there for the joke and it shows.

Any individual knob overrides the profile: `--bits`, `--rate`, `--highpass`,
`--lowpass`, `--dither`. Halving the dither from the textbook 1 LSB to 0.5 LSB
is what buys back the music at every depth without losing the grit.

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
you give it that extension. An mp3 is cut the way the player plays it: at the
`.ass`'s own crunch rate, with the same `sinc^2` rolloff over the top octave,
and no wider bitrate than the file already holds (11 kHz / 64 kbps for mild,
8 kHz / 56 for normal, 48 for heavy, 32 for meltdown). `--mp3-raw` keeps the
full band instead. `info` prints the header and the size receipt.

## What it reads

The command line reads anything ffmpeg reads. The browser player uses your
browser's own decoder, so it reads whatever your browser can, and the player
says plainly which is which instead of failing with an internal error.

| Input | Command line | In the browser |
|---|---|---|
| mp3 | yes | yes, everywhere |
| m4a / aac | yes | yes, everywhere |
| wav (8, 16, 24-bit, 32-bit float) | yes | yes, everywhere |
| flac | yes | yes, everywhere |
| ogg / vorbis | yes | Chrome, Edge, Firefox. Not Safari or iOS. |
| opus | yes | Chrome, Edge, Firefox. Not Safari or iOS. |

Mono or stereo, any sample rate from 8 kHz to 192 kHz, all of it. A file written
by either encoder decodes with either decoder.

Every combination in that table was tested before this shipped: 24 inputs
(mp3, m4a, opus, ogg, flac, wav u8/s16/s24/f32, at 22.05, 44.1, 48 and 96 kHz,
mono and stereo), each encoded in the browser and in the CLI, each decoded back
and checked against its source. All 24 pass both ways, the header validates, and
the decoded audio tracks the source envelope at 0.995 or better.

It is a real format, not a renamed WAV. There is a header with a version, a
magic number, the sample rate, the bit depth, the channel count, the payload
length and two CRC-32 checksums, and the decoder refuses anything that does not
add up. The full layout and the degradation chain are in [SPEC.md](SPEC.md).

## The player

**Live at <https://eyadmkv.github.io/ass/player/>** — open it on a phone, drop a
file on it, hear all four profiles.

`player/index.html` is a web player with a built-in encoder (one HTML file, plus
`player/lame.min.js`, the mp3 encoder it loads only when you ask for an mp3). Drop a
`.ass` file on it and it plays. Drop a normal audio file (mp3, wav, flac) and it
crushes it right there in the browser, so you can hear all four profiles without
touching the command line. Nothing is uploaded and there is no server side: the
file is read, checked and encoded in the page, and the only thing that crosses the
network is the page itself. Switching profile re-encodes instantly, and the
**Download .ass** button gives you the real file to keep, and **Download .mp3**
writes the same signal out as an mp3 at the rate, and no wider bitrate, than the
`.ass` already holds: 8 kHz / 48 kbps for heavy, 11 kHz / 64 kbps for mild, never
192 kbps of upsampled nothing. The mp3 encoder is
[lamejs](https://github.com/zhuker/lamejs) 1.2.1 (LGPL-3.0), vendored at
`player/lame.min.js`; without it the page works the same, minus that button.

A **bits** slider under the profiles is the amount of destruction on its own: the
profile picks the rate and the band, the slider decides how coarse the samples
are, 8-bit down to 4-bit, and the mp3 bitrate follows it (48 kbps at 6-bit,
32 kbps at 4). Silence stays silent either way: the dither is half a bit, so a
quiet passage still rounds to zero.

A **static** slider sits under that button. The player never plays the `.ass` at
its own rate: it plays the 96 kHz payload, which is the 8 kHz samples joined by
straight lines, and linear interpolation is itself a filter, `sinc^2(f/rate)`,
−1.8 dB at 2 kHz and −6.4 dB at 3.5. The top octave is where the dither lives,
so the player never plays it, and the mp3 was coding it at full level: 2.4 dB
above the player at 2-3 kHz and 5.4 dB at 3-4 kHz in the gaps, which is audible
hiss. The slider applies that same rolloff before encoding, from 0 (the raw
band, what the first version did) to 100 (exactly what the player plays, the
default).

It parses and checksums the header itself, so it rejects a corrupt file the same
way the CLI does. Drop the original alongside the encode and it A/Bs them.

**The waveform is the scrubber.** Tap or drag anywhere on it to move through the
track: the part you have played is drawn in the accent, the rest is grey, and the
time sits under your thumb while you drag. A tap in the first second snaps back to
zero, and a tap at the far right goes to the end. Underneath it is a real slider:
`role="slider"`, `aria-valuenow` in seconds, arrows to skip 5 seconds (30 with
shift), Home and End, space to play or pause.

The waveform is drawn from the RMS of each column, scaled to the loud end of the
track rather than to one peak. A peak envelope over a peak-normalised file is a
solid block at any length, because every column holds a sample at full scale; RMS
follows the music, so a three minute track still reads as a shape.

Loading reports itself the whole way in one bar: reading the file with the bytes
counted as they arrive, parsing the 64-byte header, verifying the payload checksum,
then the encode stages (resample, shape the band, quantise, pack, checksum). Every
step that can count its own work shows a real percentage. The one step that cannot,
the browser's own decoder, says so and shows a moving segment rather than a number
it would have to invent.

It is built for a phone first: one column, 44px minimum tap targets, the profile
buttons in a two by two grid you can hit with a thumb, and the profile, transport
and download controls inside one panel so they read as one cluster rather than
three rows. Checked at 360, 390 and 430 wide and at 844x390 landscape: no
horizontal scroll at any of them.

GitHub Pages serves this file with a ten minute cache, so a phone can keep running
an older copy after a fix ships. The page checks itself on load and moves to the
current file if what it has is stale, so a plain reload is always enough.

```
cd ass-format
python3 -m http.server 8000
```

Then open <http://localhost:8000/player/>. The bundled demos load with one click
when it is served this way, which is also how the hosted copy works. Opening `player/index.html` directly still works for
your own files.

The browser encoder follows the same chain as the Python one and writes the same
container, byte for byte in layout. It uses its own small PRNG for the dither, so
a file encoded in the browser is not bit-identical to one encoded from the CLI at
the same settings, but either decoder reads both.

## Demo audio

Both sources are free to share. Encoded at the two ends of the range so you can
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

Both demo clips are 10 seconds, re-encoded at 192 kbps MP3 so the "before" file
is a normal, honest listening copy. `demo/listen/` holds the four encodes as mp3
so you can play them anywhere without the decoder.

Regenerate them all with:

```
./demo/make-demos.sh
```

## Why the file is bigger

The payload is stored at 96 kHz, 32-bit float, mono, uncompressed: 384,000 bytes
per second. A 192 kbps MP3 carries 24,000. So the file spends 16 times the space
on a signal whose real content is 8 kHz at 6 to 8 bits. Every byte of that
payload is audio the decoder reads and plays, interpolated up from a signal
twelve times smaller. It is not padding.

If a source is already huge, the encoder climbs a ladder (48 kHz/16 up to
384 kHz/32) until the output genuinely beats it.

## Why 8 kHz

Because that is what a phone line is, and the whole point is that the file is
named after what it sounds like.

## Licence

MIT for the code. The demo audio keeps its own licences, listed above.

## Speed in the browser

Encoding a 3 minute track to the heavy profile produces a 68,956,528 byte file.
Measured in headless Chrome on a 2-core VM, alternating the old and new builds
over the same file, medians of repeated runs, with a profiler inside the page:

| stage | before | after |
| --- | --- | --- |
| resample to 8 kHz (browser internals) | 49 ms | 46 ms |
| band filter, two 127-tap FIRs | 1456 ms | 570 ms |
| dither and quantise | 81 ms | 48 ms |
| pack 65.8 MB of float32 | 593 ms | 183 ms |
| checksum the payload | 199 ms | 202 ms |
| **whole encode** | **2431 ms** | **1091 ms** |
| **drop to playing, end to end** | **3040 ms** | **1840 ms** |

The output is byte-identical before and after: 68,956,528 bytes, fnv1a ab91ece2.

What changed: the band filter uses the kernel's symmetry (64 multiply-adds per
sample instead of 127) with the bounds checks hoisted out of the loop; the
upsample writes straight into the payload with the same hoisted checks instead
of building a second 65 MB buffer and copying it; quantise works in place; the
payload checksum is computed once, in the stage that reports it, instead of once
while packing and again when the finished file is re-read.

Where the floor is: the decoder and the resampler are the browser's own, about
45 ms here and not something the page can touch. The remaining 570 ms is 366
million multiply-adds, which is what a 127-tap band filter costs on 1.4 million
samples; it is the honest price of the sound. A mid-range phone runs this
JavaScript roughly three to five times slower than this VM, so expect the same
track to take about 5 to 7 seconds there, against 12 to 15 before.
