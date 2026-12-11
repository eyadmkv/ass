#!/usr/bin/env python3
"""
ass - the Ass Audio Sound format.

An audio format that takes any file ffmpeg can read, crushes it down to a
mono, low-rate, low-bit dithered signal, then stores that signal uncompressed
at a high nominal rate and depth. The result sounds worse than the source and
is several times larger than it.

    ass encode song.mp3 song.ass
    ass decode song.ass song.wav
    ass info   song.ass

Requires: ffmpeg on PATH, numpy.
"""

import argparse
import binascii
import os
import struct
import subprocess
import sys
import tempfile

import numpy as np

MAGIC = b"\x89ASS\r\n\x1a\n"
VERSION = 1
HEADER_LEN = 64

CODEC_PCM_S16LE = 1
CODEC_PCM_F32LE = 2

# codec id -> (nominal bits, bytes per sample, ffmpeg codec name)
CODECS = {
    CODEC_PCM_S16LE: (16, 2, "pcm_s16le"),
    CODEC_PCM_F32LE: (32, 4, "pcm_f32le"),
}

UPSAMPLE_LINEAR = 1
UPSAMPLE_ZOH = 2
UPSAMPLE_NAMES = {UPSAMPLE_LINEAR: "linear", UPSAMPLE_ZOH: "zero-order-hold"}

# Nominal ladder used by --auto-bigger: (rate, bits). Ordered by bytes/second.
LADDER = [
    (48000, 16),   # 96 kB/s
    (96000, 16),   # 192 kB/s
    (96000, 32),   # 384 kB/s
    (192000, 32),  # 768 kB/s
    (384000, 32),  # 1536 kB/s
]

DEFAULT_RATE = 96000
DEFAULT_BITS = 32

# How hard to crush. rate/bits are the real information content; the band is the
# telephone filter in front of the quantiser; dither is in LSBs (1.0 = textbook
# TPDF, 0.5 keeps the grit but buys back ~3 dB of music).
PROFILES = {
    "mild":     dict(rate=11025, bits=8, highpass=150, lowpass=3400, dither=0.5),
    "normal":   dict(rate=8000,  bits=7, highpass=200, lowpass=3400, dither=0.5),
    "heavy":    dict(rate=8000,  bits=6, highpass=200, lowpass=3000, dither=0.5),
    "meltdown": dict(rate=8000,  bits=4, highpass=200, lowpass=2600, dither=1.0),
}


# MP3 sample rates and the legal bitrates at each: MPEG-2 and 2.5 up to 24 kHz,
# MPEG-1 above it.
MP3_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
MP3_KBPS_LO = (8, 16, 24, 32, 40, 48, 56, 64)
MP3_KBPS_HI = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)

# The player never plays an .ass at its own rate: it plays the nominal payload,
# which is the crunch samples joined by straight lines, and linear interpolation
# is itself a filter, sinc^2(f/rate), -1.8 dB at 2 kHz and -6.4 at 3.5. That is
# the sound the format has, and it is why the top octave, where the dither
# lives, is not audible there. This is that same filter sampled back down to the
# crunch rate, 23 taps, so a decoded mp3 matches the player instead of carrying
# the top octave at full level.
INTERP_TAPS = (
    0.0002, -0.0011, 0.0016, -0.0028, 0.0043, -0.0061, 0.0081, -0.0106,
    0.0145, -0.0248, 0.1113, 0.7616, 0.1712, -0.0415, 0.0239, -0.0163,
    0.0116, -0.0081, 0.0054, -0.0033, 0.0019, -0.0012, 0.0002,
)


def mp3_plan(h):
    """The rate and bitrate an mp3 of this .ass should be cut at.

    Same rule as the player: the highest rate MP3 can carry that is not above
    the crunch rate (never up), and the highest legal bitrate that is not wider
    than the file already holds (crunch rate x crunch bits)."""
    rate = MP3_RATES[0]
    for r in MP3_RATES:
        if r <= h["crunch_rate"]:
            rate = r
    table = MP3_KBPS_LO if rate <= 24000 else MP3_KBPS_HI
    held = h["crunch_rate"] * h["crunch_bits"]
    kbps = table[0]
    for k in table:
        if k * 1000 <= held:
            kbps = k
    return rate, kbps


def resample_linear(x, src_rate, dst_rate):
    if src_rate == dst_rate:
        return x
    ratio = dst_rate / float(src_rate)
    n = max(1, int(round(len(x) * ratio)))
    pos = np.arange(n) * (src_rate / float(dst_rate))
    i0 = np.floor(pos).astype(np.int64)
    f = pos - i0
    i0 = np.clip(i0, 0, len(x) - 1)
    i1 = np.clip(i0 + 1, 0, len(x) - 1)
    return (x[i0] + (x[i1] - x[i0]) * f).astype(np.float32)


class AssError(Exception):
    pass


# --------------------------------------------------------------------------
# header
# --------------------------------------------------------------------------

def build_header(codec_id, channels, nominal_rate, nominal_bits, crunch_rate,
                 crunch_bits, dither_seed, payload_len, payload_crc,
                 frame_count, upsample_mode, flags, source_bytes):
    h = bytearray(HEADER_LEN)
    h[0:8] = MAGIC
    struct.pack_into("<H", h, 8, VERSION)
    struct.pack_into("<H", h, 10, HEADER_LEN)
    h[12] = codec_id
    h[13] = channels
    struct.pack_into("<I", h, 14, nominal_rate)
    struct.pack_into("<H", h, 18, nominal_bits)
    struct.pack_into("<I", h, 20, crunch_rate)
    struct.pack_into("<H", h, 24, crunch_bits)
    struct.pack_into("<H", h, 26, dither_seed)
    struct.pack_into("<I", h, 28, payload_len)
    struct.pack_into("<I", h, 32, payload_crc & 0xFFFFFFFF)
    struct.pack_into("<I", h, 40, frame_count)
    h[44] = upsample_mode
    h[45] = flags
    struct.pack_into("<Q", h, 48, source_bytes)
    # header_crc32 covers bytes 0..35 and lives at offset 36
    struct.pack_into("<I", h, 36, binascii.crc32(bytes(h[0:36])) & 0xFFFFFFFF)
    return bytes(h)


def parse_header(data, check_payload=True):
    if len(data) < HEADER_LEN:
        raise AssError("file is %d bytes, too short to hold a %d-byte header"
                       % (len(data), HEADER_LEN))
    if data[0:8] != MAGIC:
        raise AssError("not an .ass file (bad magic bytes)")
    (version,) = struct.unpack_from("<H", data, 8)
    if version != VERSION:
        raise AssError("unsupported .ass version %d (this build reads version %d)"
                       % (version, VERSION))
    (header_len,) = struct.unpack_from("<H", data, 10)
    if header_len != HEADER_LEN:
        raise AssError("header length is %d, expected %d" % (header_len, HEADER_LEN))
    (stored_crc,) = struct.unpack_from("<I", data, 36)
    actual_crc = binascii.crc32(bytes(data[0:36])) & 0xFFFFFFFF
    if stored_crc != actual_crc:
        raise AssError("header checksum mismatch (stored %08x, computed %08x): "
                       "the header is corrupt" % (stored_crc, actual_crc))

    h = {
        "version": version,
        "header_len": header_len,
        "codec_id": data[12],
        "channels": data[13],
        "nominal_rate": struct.unpack_from("<I", data, 14)[0],
        "nominal_bits": struct.unpack_from("<H", data, 18)[0],
        "crunch_rate": struct.unpack_from("<I", data, 20)[0],
        "crunch_bits": struct.unpack_from("<H", data, 24)[0],
        "dither_seed": struct.unpack_from("<H", data, 26)[0],
        "payload_len": struct.unpack_from("<I", data, 28)[0],
        "payload_crc": struct.unpack_from("<I", data, 32)[0],
        "frame_count": struct.unpack_from("<I", data, 40)[0],
        "upsample_mode": data[44],
        "flags": data[45],
        "source_bytes": struct.unpack_from("<Q", data, 48)[0],
    }

    if h["codec_id"] not in CODECS:
        raise AssError("unknown codec id %d" % h["codec_id"])
    if h["nominal_bits"] != CODECS[h["codec_id"]][0]:
        raise AssError("header says %d-bit but codec id %d is %d-bit"
                       % (h["nominal_bits"], h["codec_id"], CODECS[h["codec_id"]][0]))
    if not 1 <= h["channels"] <= 8:
        raise AssError("impossible channel count %d" % h["channels"])
    if not 8000 <= h["nominal_rate"] <= 384000:
        raise AssError("nominal rate %d Hz is outside 8000-384000" % h["nominal_rate"])
    if h["upsample_mode"] not in UPSAMPLE_NAMES:
        raise AssError("unknown upsample mode %d" % h["upsample_mode"])

    body = data[header_len:]
    if len(body) != h["payload_len"]:
        raise AssError("payload is %d bytes but the header says %d: truncated or padded file"
                       % (len(body), h["payload_len"]))

    bps = CODECS[h["codec_id"]][1]
    expected = h["frame_count"] * h["channels"] * bps
    if expected != h["payload_len"]:
        raise AssError("header is inconsistent: %d frames x %d ch x %d bytes = %d, "
                       "but payload_len is %d"
                       % (h["frame_count"], h["channels"], bps, expected, h["payload_len"]))

    if check_payload:
        actual = binascii.crc32(body) & 0xFFFFFFFF
        if actual != h["payload_crc"]:
            raise AssError("payload checksum mismatch (stored %08x, computed %08x): "
                           "the audio data is corrupt" % (h["payload_crc"], actual))

    return h, body


# --------------------------------------------------------------------------
# dsp
# --------------------------------------------------------------------------

def design_lowpass(num_taps, cutoff_hz, rate):
    """Windowed-sinc FIR lowpass."""
    n = np.arange(num_taps) - (num_taps - 1) / 2.0
    fc = float(cutoff_hz) / float(rate)
    if fc >= 0.5:
        return np.array([1.0])
    h = 2.0 * fc * np.sinc(2.0 * fc * n) * np.hamming(num_taps)
    return h / h.sum()


def band_shape(x, rate, highpass_hz, lowpass_hz):
    """Phone-band the signal: thin it out and dull it off."""
    taps = 127
    if highpass_hz and highpass_hz > 0:
        lp = design_lowpass(taps, highpass_hz, rate)
        hp = -lp
        hp[taps // 2] += 1.0
        x = np.convolve(x, hp, mode="same")
    if lowpass_hz and lowpass_hz > 0:
        x = np.convolve(x, design_lowpass(taps, lowpass_hz, rate), mode="same")
    return x


def quantize(x, bits, rng, dither=1.0):
    """Round to `bits` with TPDF dither, the way a bad 2005 chip would."""
    levels = 1 << bits
    step = 1.0 / (levels / 2.0)
    # TPDF: sum of two uniforms, peak-to-peak dither*step
    dither = (rng.random(x.size) - rng.random(x.size)) * step * dither
    k = np.round((x + dither) / step)
    k = np.clip(k, -levels // 2, levels // 2 - 1)
    return k * step


def upsample(x, src_rate, dst_rate, mode):
    if src_rate == dst_rate:
        return x.copy()
    ratio = dst_rate / float(src_rate)
    n_out = int(round(x.size * ratio))
    pos = np.arange(n_out) / ratio
    if mode == UPSAMPLE_ZOH:
        idx = np.floor(pos).astype(np.int64)
        np.clip(idx, 0, x.size - 1, out=idx)
        return x[idx]
    return np.interp(pos, np.arange(x.size), x)


# --------------------------------------------------------------------------
# io
# --------------------------------------------------------------------------

def decode_source_to_mono(path, rate, start=None, duration=None):
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0"]
    if start is not None:
        cmd += ["-ss", str(start)]
    if duration is not None:
        cmd += ["-t", str(duration)]
    cmd += ["-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise AssError("ffmpeg could not decode %s\n  %s"
                       % (path, "\n  ".join(msg[-4:]) if msg else "(no message)"))
    if not proc.stdout:
        raise AssError("ffmpeg produced no audio for %s (no audio stream?)" % path)
    return np.frombuffer(proc.stdout, dtype="<f4").astype(np.float64)


def probe_duration(path):
    proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                           "-of", "default=nw=1:nk=1", path], capture_output=True)
    try:
        return float(proc.stdout.decode().strip())
    except (ValueError, AttributeError):
        return None


def write_wav_float32(path, samples, rate, channels=1):
    """32-bit float WAV, WAVE_FORMAT_IEEE_FLOAT with a fact chunk."""
    raw = np.asarray(samples, dtype="<f4").tobytes()
    block_align = channels * 4
    byte_rate = rate * block_align
    data_len = len(raw)
    fmt = struct.pack("<HHIIHH", 3, channels, rate, byte_rate, block_align, 32)
    fact = struct.pack("<I", len(raw) // block_align)
    chunks = (b"fmt " + struct.pack("<I", len(fmt)) + fmt
              + b"fact" + struct.pack("<I", len(fact)) + fact
              + b"data" + struct.pack("<I", data_len) + raw)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)


def human(nbytes):
    for unit in ("B", "kB", "MB", "GB"):
        if nbytes < 1024 or unit == "GB":
            return ("%d %s" % (nbytes, unit)) if unit == "B" else ("%.1f %s" % (nbytes, unit))
        nbytes /= 1024.0


def fmt_duration(seconds):
    m, s = divmod(seconds, 60)
    if m >= 60:
        h, m = divmod(int(m), 60)
        return "%d:%02d:%05.2f" % (h, m, s)
    return "%d:%05.2f" % (m, s)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_encode(args):
    if not os.path.isfile(args.input):
        raise AssError("no such file: %s" % args.input)

    src_bytes = os.path.getsize(args.input)
    x = decode_source_to_mono(args.input, args.crunch_rate, args.start, args.duration)
    if x.size == 0:
        raise AssError("decoded zero samples from %s" % args.input)

    x = band_shape(x, args.crunch_rate, args.highpass, args.lowpass)

    peak = float(np.max(np.abs(x))) if x.size else 0.0
    flags = 0
    if peak > 0:
        x = x / peak * 0.89
        flags |= 1

    rng = np.random.default_rng(args.seed)
    x = quantize(x, args.crunch_bits, rng, args.dither)

    frames_in = x.size
    seconds = frames_in / float(args.crunch_rate)

    # if only part of the source was encoded, compare against that part only
    full_seconds = probe_duration(args.input)
    if full_seconds and full_seconds > 0 and seconds < full_seconds * 0.999:
        src_bytes = max(1, int(src_bytes * (seconds / full_seconds)))

    # pick the nominal rate/depth
    nominal_rate, nominal_bits = args.nominal_rate, args.nominal_bits
    if args.auto_bigger:
        needed = src_bytes / max(seconds, 1e-9) * 1.02
        for rate, bits in LADDER:
            bps = 4 if bits == 32 else 2
            if rate * bps >= needed and (rate, bits) >= (nominal_rate, nominal_bits):
                nominal_rate, nominal_bits = rate, bits
                break
        else:
            nominal_rate, nominal_bits = LADDER[-1]

    codec_id = CODEC_PCM_F32LE if nominal_bits == 32 else CODEC_PCM_S16LE
    y = upsample(x, args.crunch_rate, nominal_rate, args.upsample_mode)

    if codec_id == CODEC_PCM_F32LE:
        payload = y.astype("<f4").tobytes()
    else:
        payload = np.clip(np.round(y * 32767.0), -32768, 32767).astype("<i2").tobytes()

    header = build_header(
        codec_id=codec_id, channels=1, nominal_rate=nominal_rate,
        nominal_bits=nominal_bits, crunch_rate=args.crunch_rate,
        crunch_bits=args.crunch_bits, dither_seed=args.seed & 0xFFFF,
        payload_len=len(payload),
        payload_crc=binascii.crc32(payload) & 0xFFFFFFFF,
        frame_count=y.size, upsample_mode=args.upsample_mode, flags=flags,
        source_bytes=src_bytes,
    )

    with open(args.output, "wb") as f:
        f.write(header)
        f.write(payload)

    out_bytes = len(header) + len(payload)
    ratio = out_bytes / float(src_bytes) if src_bytes else 0.0
    nominal_bps = nominal_rate * (4 if nominal_bits == 32 else 2)

    print("in     %-40s %9s  %s" % (os.path.basename(args.input), human(src_bytes),
                                    fmt_duration(seconds)))
    print("out    %-40s %9s  %s" % (os.path.basename(args.output), human(out_bytes),
                                    fmt_duration(seconds)))
    print("ratio  %.2fx larger than the source" % ratio)
    print("nominal %d Hz / %d-bit %s mono, uncompressed = %s/s"
          % (nominal_rate, nominal_bits,
             "float" if nominal_bits == 32 else "int", human(nominal_bps)))
    print("crunch  %s: %d Hz / %d-bit dithered mono, %.0f-%.0f Hz band"
          % (args.profile, args.crunch_rate, args.crunch_bits,
             args.highpass, args.lowpass))
    if ratio < 1.0:
        print("note   the output is SMALLER than the source. The source was already "
              "uncompressed and huge; try --nominal-rate 384000 or a bigger ladder.")
    return 0


def cmd_decode(args):
    with open(args.input, "rb") as f:
        data = f.read()
    h, body = parse_header(data)

    bps = CODECS[h["codec_id"]][1]
    if h["codec_id"] == CODEC_PCM_F32LE:
        samples = np.frombuffer(body, dtype="<f4")
    else:
        samples = np.frombuffer(body, dtype="<i2").astype(np.float32) / 32767.0

    ext = os.path.splitext(args.output)[1].lower()
    out_rate, out_ch = h["nominal_rate"], h["channels"]
    if ext in (".wav", ".wave"):
        write_wav_float32(args.output, samples, h["nominal_rate"], h["channels"])
    else:
        with tempfile.TemporaryDirectory() as td:
            tmp = os.path.join(td, "out.wav")
            codec = {".mp3": "libmp3lame", ".flac": "flac", ".ogg": "libvorbis",
                     ".m4a": "aac", ".opus": "libopus"}.get(ext)
            if codec is None:
                raise AssError("do not know how to write %s; use .wav, .mp3, .flac, "
                               ".ogg, .m4a or .opus" % (ext or "(no extension)"))
            if ext == ".mp3":
                # cut at the crunch rate, not at the 96 kHz the payload is stored
                # at, and no wider than the file already holds: nothing added back
                out_rate, kbps = mp3_plan(h)
                mono = resample_linear(samples, h["nominal_rate"], out_rate)
                if not args.mp3_raw:
                    mono = np.convolve(mono, np.asarray(INTERP_TAPS, dtype=np.float64),
                                       mode="same").astype(np.float32)
                out_ch = 1
                write_wav_float32(tmp, mono, out_rate, 1)
                extra = ["-b:a", "%dk" % kbps, "-ar", str(out_rate), "-ac", "1"]
            else:
                write_wav_float32(tmp, samples, h["nominal_rate"], h["channels"])
                extra = []
            proc = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y",
                                   "-i", tmp, "-c:a", codec] + extra + [args.output],
                                  capture_output=True)
            if proc.returncode != 0:
                raise AssError("ffmpeg failed to write %s:\n  %s"
                               % (args.output,
                                  proc.stderr.decode("utf-8", "replace").strip()[-400:]))

    print("wrote %s  (%s, %d Hz, %d ch, %s, %s)"
          % (args.output, human(os.path.getsize(args.output)), out_rate,
             out_ch, fmt_duration(h["frame_count"] / float(h["nominal_rate"])),
             UPSAMPLE_NAMES[h["upsample_mode"]]))
    return 0


def cmd_info(args):
    with open(args.input, "rb") as f:
        data = f.read()
    h, body = parse_header(data, check_payload=True)

    seconds = h["frame_count"] / float(h["nominal_rate"])
    bps = h["nominal_rate"] * CODECS[h["codec_id"]][1]
    file_bytes = os.path.getsize(args.input)

    print("%s" % args.input)
    print("  format          .ass version %d, header %d bytes" % (h["version"], h["header_len"]))
    print("  payload         %s, %d frames" % (human(h["payload_len"]), h["frame_count"]))
    print("  duration        %s" % fmt_duration(seconds))
    print("  nominal         %d Hz / %d-bit %s, %d channel(s) = %s/s uncompressed"
          % (h["nominal_rate"], h["nominal_bits"],
             "float" if h["codec_id"] == CODEC_PCM_F32LE else "int",
             h["channels"], human(bps)))
    print("  crunch          %d Hz / %d-bit dithered (dither seed %d)"
          % (h["crunch_rate"], h["crunch_bits"], h["dither_seed"]))
    print("  upsampling      %s" % UPSAMPLE_NAMES[h["upsample_mode"]])
    print("  peak normalised %s" % ("yes" if h["flags"] & 1 else "no"))
    print("  checksums       header OK, payload OK")
    if h["source_bytes"]:
        print("  source          %s -> %.2fx larger"
              % (human(h["source_bytes"]), file_bytes / float(h["source_bytes"])))
    else:
        print("  source          not recorded")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="ass",
        description="Convert audio to the .ass format: crunchier, lower bit, bigger.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("encode", help="audio file -> .ass")
    e.add_argument("input")
    e.add_argument("output")
    e.add_argument("--profile", choices=sorted(PROFILES), default="normal",
                   help="how hard to crush: mild, normal, heavy or meltdown "
                        "(default normal). Explicit flags below override it.")
    e.add_argument("--bits", dest="crunch_bits", type=int, default=None,
                   help="effective bit depth of the audio")
    e.add_argument("--rate", dest="crunch_rate", type=int, default=None,
                   help="effective sample rate in Hz")
    e.add_argument("--highpass", type=float, default=None,
                   help="band-shaping highpass in Hz")
    e.add_argument("--lowpass", type=float, default=None,
                   help="band-shaping lowpass in Hz")
    e.add_argument("--dither", type=float, default=None,
                   help="dither amount in LSBs (1.0 = textbook TPDF, 0 = none)")
    e.add_argument("--nominal-rate", type=int, default=DEFAULT_RATE,
                   help="rate the audio is stored at, uncompressed (default %d)" % DEFAULT_RATE)
    e.add_argument("--nominal-bits", type=int, default=DEFAULT_BITS, choices=(16, 32),
                   help="depth the audio is stored at (default %d)" % DEFAULT_BITS)
    e.add_argument("--upsample", choices=("linear", "zoh"), default="linear",
                   help="how to reach the nominal rate (default linear)")
    e.add_argument("--seed", type=int, default=2005, help="dither seed (default 2005)")
    e.add_argument("--start", type=float, default=None, help="skip this many seconds")
    e.add_argument("--duration", type=float, default=None, help="encode only this many seconds")
    e.add_argument("--no-auto-bigger", dest="auto_bigger", action="store_false",
                   help="do not raise the nominal rate to guarantee a bigger file")
    e.set_defaults(func=cmd_encode, auto_bigger=True)

    d = sub.add_parser("decode", help=".ass -> wav/mp3/flac/ogg")
    d.add_argument("input")
    d.add_argument("output")
    d.add_argument("--mp3-raw", action="store_true",
                   help="write the mp3 at the full crunch band, without the "
                        "player's own rolloff (the top octave will hiss)")
    d.set_defaults(func=cmd_decode, mp3_raw=False)

    i = sub.add_parser("info", help="print the header of an .ass file")
    i.add_argument("input")
    i.set_defaults(func=cmd_info)

    args = ap.parse_args(argv)
    if getattr(args, "profile", None):
        prof = PROFILES[args.profile]
        if args.crunch_bits is None: args.crunch_bits = prof["bits"]
        if args.crunch_rate is None: args.crunch_rate = prof["rate"]
        if args.highpass is None:    args.highpass = prof["highpass"]
        if args.lowpass is None:     args.lowpass = prof["lowpass"]
        if args.dither is None:      args.dither = prof["dither"]
    args.upsample_mode = (UPSAMPLE_LINEAR if getattr(args, "upsample", "linear") == "linear"
                          else UPSAMPLE_ZOH)
    try:
        return args.func(args)
    except AssError as exc:
        print("ass: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
