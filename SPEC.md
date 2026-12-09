# The .ass format

**Ass Audio Sound**, version 1.

`.ass` is an audio format designed to make a file worse and bigger at the same
time. It takes any audio ffmpeg can read, throws away most of the information in
it, and then stores what is left uncompressed at a rate and depth far higher than
it deserves. The result sounds like a cheap 2005 ringtone and is 10 to 25 times
larger than the MP3 you fed it.

This document is the format. The encoder is `ass.py`.

---

## 1. Container layout

A `.ass` file is a 64-byte header followed by a raw PCM payload. There is no
compression, no framing and no metadata beyond what is in the header. Integers
are little-endian.

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0  | 8 | `magic`         | `89 41 53 53 0D 0A 1A 0A` (`\x89ASS\r\n\x1a\n`) |
| 8  | 2 | `version`       | `1` |
| 10 | 2 | `header_len`    | `64` |
| 12 | 1 | `codec_id`      | `1` = signed 16-bit int, `2` = 32-bit float |
| 13 | 1 | `channels`      | always `1` for files this encoder writes |
| 14 | 4 | `nominal_rate`  | Hz the payload is stored at |
| 18 | 2 | `nominal_bits`  | `16` or `32`, must agree with `codec_id` |
| 20 | 4 | `crunch_rate`   | Hz the audio was actually reduced to |
| 24 | 2 | `crunch_bits`   | bits the audio was actually reduced to |
| 26 | 2 | `dither_seed`   | RNG seed used for the dither |
| 28 | 4 | `payload_len`   | bytes of payload after the header |
| 32 | 4 | `payload_crc32` | CRC-32 of the payload |
| 36 | 4 | `header_crc32`  | CRC-32 of bytes 0 to 35 |
| 40 | 4 | `frame_count`   | frames in the payload |
| 44 | 1 | `upsample_mode` | `1` = linear, `2` = zero-order hold |
| 45 | 1 | `flags`         | bit 0: peak normalised |
| 46 | 2 | reserved        | zero |
| 48 | 8 | `source_bytes`  | size of the file this was made from, for the size receipt |
| 56 | 8 | reserved        | zero |

The payload is `frame_count * channels * (nominal_bits / 8)` bytes of
interleaved PCM, in the byte order and integer convention ffmpeg's
`pcm_s16le` and `pcm_f32le` use.

## 2. Validation

A decoder must refuse a file rather than guess. `ass decode` checks, in order:

1. length is at least 64 bytes;
2. the magic matches;
3. `version` is 1 and `header_len` is 64;
4. `header_crc32` matches a fresh CRC-32 of bytes 0 to 35;
5. `codec_id` is known, and `nominal_bits` agrees with it;
6. `channels` is 1 to 8 and `nominal_rate` is 8000 to 384000 Hz;
7. `upsample_mode` is known;
8. `payload_len` equals the bytes actually present, so truncation and padding
   are both caught;
9. `frame_count * channels * bytes_per_sample` equals `payload_len`;
10. `payload_crc32` matches a fresh CRC-32 of the payload.

Any failure is a hard error with a specific message. A single flipped byte
anywhere in the file is detected.

## 3. The degradation chain

Encoding runs these steps in order. Everything up to step 5 happens at
`crunch_rate`, which is where the damage is done.

1. **Decode and downmix.** ffmpeg decodes the input to mono 32-bit float at
   `crunch_rate`. Resampling to 8 kHz applies the anti-alias filter, which is
   the first real cut.
2. **Band shaping.** A 127-tap windowed-sinc FIR highpass at `highpass` Hz and a
   matching lowpass at `lowpass` Hz. This is the telephone filter. It removes
   the bass and the air in one go.
3. **Peak normalise.** Scaled so the peak sits at 0.89. Without this a quiet
   recording would only use a couple of quantisation levels and dissolve.
4. **Quantise with dither.** Round to `crunch_bits` with TPDF dither scaled to
   `dither` LSBs. The dither is what turns banding into hiss instead of a
   staircase, and it is why the noise floor rises with the bit depth going down.
5. **Upsample.** Linear interpolation (or zero-order hold) from `crunch_rate` to
   `nominal_rate`. This invents samples. It does not invent information.
6. **Pack.** Float32 or int16, uncompressed, with the header above.

Steps 1 to 4 are the ones you hear. Step 5 is the one you pay for.

## 4. Why the file is bigger

The payload is stored at `nominal_rate` with `nominal_bits`, uncompressed:

    96,000 Hz x 32-bit float x 1 channel = 384,000 bytes per second

An MP3 at 192 kbps carries 24,000 bytes per second. So the .ass file spends
16 times the space to store a signal whose real content is 8,000 Hz at 7 bits,
which would fit in about 7,000 bytes per second if anyone were being honest.

The bloat is not padding. Every byte in the payload is audio the decoder reads
and plays. It is just audio that was interpolated up from a signal twelve times
smaller. The crunch and the bloat come from the same decision: store a cheap
signal expensively.

If a source is already huge (a 24-bit 96 kHz stereo WAV, say), the encoder
climbs a ladder of nominal settings until the output is genuinely larger:
48 kHz/16, 96 kHz/16, 96 kHz/32, 192 kHz/32, 384 kHz/32. It picks the first one
that beats the source and reports which. `--no-auto-bigger` turns this off.

## 5. Profiles

| Profile | Rate | Bits | Band | Dither | Sounds like |
|---|---|---|---|---|---|
| `mild` | 11025 Hz | 8 | 150-3400 Hz | 0.5 LSB | a bad phone call you can still enjoy |
| `normal` (default) | 8000 Hz | 7 | 200-3400 Hz | 0.5 LSB | a 2005 ringtone |
| `heavy` | 8000 Hz | 6 | 200-3000 Hz | 0.5 LSB | the same ringtone, played through a wall |
| `meltdown` | 8000 Hz | 4 | 200-2600 Hz | 1.0 LSB | a fax machine remembering a song |

Every flag (`--bits`, `--rate`, `--highpass`, `--lowpass`, `--dither`) overrides
the profile, so the profiles are just starting points.

Measured against the source, using the correlation of log-magnitude spectra in
the 80 to 3400 Hz band as a rough "can you still tell what this is" score:

| | Bach, Goldberg Aria (solo piano, worst case) | 1922 blues 78 (band, easiest case) |
|---|---|---|
| `mild`  | 0.89 | 0.95 |
| `heavy` | 0.74 | 0.89 |

Solo piano with a wide dynamic range is the hard case. Anything with a beat and
a steady level survives better.

The browser player in `player/` carries the same four profiles and the same
chain, so a file it writes is readable by this decoder and vice versa. It uses
its own small PRNG for the dither, so `dither_seed` records the intent rather
than a bit-exact reproduction: two encoders given the same seed produce
different noise, both valid.

## 6. Commands

```
python3 ass.py encode in.mp3 out.ass              # default profile
python3 ass.py encode in.mp3 out.ass --profile mild
python3 ass.py encode in.mp3 out.ass --profile heavy
python3 ass.py encode in.mp3 out.ass --bits 5 --rate 8000 --lowpass 2800
python3 ass.py decode out.ass out.wav             # 32-bit float WAV
python3 ass.py decode out.ass out.mp3             # or mp3, flac, ogg, m4a, opus
python3 ass.py info   out.ass                     # print the header
```
