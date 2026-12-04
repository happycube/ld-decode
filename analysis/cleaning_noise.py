#!/usr/bin/env python3
"""
cleaning_noise - whether the RF cleaning adds noise to a decode

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

The VITS conformance lane judges levels, responses and gains; nothing in it
says whether a decode got noisier.  The cleaning (clock lines, audio
crosstalk, chroma leak) exists to take interference out, so the one thing it
must never do is put noise in.  This compares two decodes of the same cut,
one cleaned and one with the RF as it is, made otherwise alike (the same
servos held), on the lines that carry nothing:

- the blank VBI lines of each frame, 10-60 us into the line, where both
  decodes sit within 3 IRE of blanking and neither swings more than 8 IRE;
- each line's noise is its rms after a straight line is taken off,
  **within the video band** (PAL 5.5 MHz, NTSC 4.2 MHz): above it a
  LaserDisc carries no picture, and on some PAL cuts 80-94 % of a blank
  line's power sits there in steady lines no monitor shows, which would
  swamp what the cleaning does to the picture;
- the decodes are paired frame by frame, so what the disc's own noise does
  from frame to frame cancels, and the change's standard error comes from
  the frames themselves.

It fails when the cleaned decode is noisier by more than three standard
errors of the change: a measured increase, not a threshold picked to pass.

Usage: cleaning_noise.py CLEANED.cvbs AS_IT_IS.cvbs [--ntsc]
"""

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from lddecode.params import CVBSParams_NTSC, CVBSParams_PAL  # noqa: E402

#: The video band the noise is measured in (Hz).
VIDEO_BAND_HZ = {"PAL": 5.5e6, "NTSC": 4.2e6}
#: The part of each line measured (us after its start).
WINDOW_US = (10.0, 60.0)
#: A blank line: its mean within this of blanking, its swing under that (IRE).
BLANK_WITHIN_IRE = 3.0
BLANK_SWING_IRE = 8.0
#: Standard errors of the change past which the cleaning added noise.
MAX_SIGMAS = 3.0


def system_params(system):
    """The CVBS parameters, sample type and levels (in stored units)."""
    if system == "PAL":
        p = CVBSParams_PAL
        lv = p["levels"]
        return p, np.dtype("<i2"), float(lv["blanking"]), float(lv["white"])
    p = CVBSParams_NTSC
    lv = p["levels"]
    return p, np.dtype("<u2"), float(lv["blanking"] * 64), float(lv["white"] * 64)


def line_starts(system):
    """The first sample of each line of a stored frame."""
    p = CVBSParams_PAL if system == "PAL" else CVBSParams_NTSC
    if system == "PAL":
        num, den = p["samples_per_line"]
        return [-(-(k * num) // den) for k in range(p["frame_lines"])]
    return [k * p["samples_per_line"] for k in range(p["frame_lines"])]


def frame_lines(frames, system):
    """frames x lines x samples: the measured window of every line."""
    p = CVBSParams_PAL if system == "PAL" else CVBSParams_NTSC
    fs = p["fs_hz"]
    a, b = (int(round(t * 1e-6 * fs)) for t in WINDOW_US)
    starts = line_starts(system)
    return np.stack([frames[:, s + a:s + b] for s in starts], axis=1)


def band_noise(lines, fs, top_hz, per_ire):
    """Each line's rms within the video band, a straight line taken off
    (frames x lines, in IRE)."""
    z = lines - lines.mean(axis=-1, keepdims=True)
    x = np.arange(z.shape[-1], dtype=np.float64)
    x -= x.mean()
    z = z - (z * x).sum(axis=-1, keepdims=True) / (x * x).sum() * x
    spec = np.fft.rfft(z, axis=-1)
    spec[..., np.fft.rfftfreq(z.shape[-1], 1.0 / fs) >= top_hz] = 0.0
    return np.fft.irfft(spec, z.shape[-1], axis=-1).std(axis=-1) / per_ire


def compare(cleaned, as_it_is, system):
    """The two decodes' blank-line noise in the video band, paired by frame.

    `cleaned` and `as_it_is` are frames x samples arrays in stored units.
    Returns a dict: both noises, the change and its standard error (IRE),
    the frames and lines used, and the verdict.
    """
    p, _, blank, white = system_params(system)
    per = (white - blank) / 100.0
    n = min(len(cleaned), len(as_it_is))
    la = frame_lines(as_it_is[:n].astype(np.float64), system)
    lb = frame_lines(cleaned[:n].astype(np.float64), system)
    ok = ((np.abs(la.mean(axis=2) - blank) < BLANK_WITHIN_IRE * per).all(axis=0)
          & (np.abs(lb.mean(axis=2) - blank) < BLANK_WITHIN_IRE * per).all(axis=0)
          & (la.std(axis=2).mean(axis=0) < BLANK_SWING_IRE * per))
    lines = int(ok.sum())
    if n < 2 or lines == 0:
        return {"verdict": "SKIPPED", "frames": n, "lines": lines}
    top = VIDEO_BAND_HZ[system]
    na = band_noise(la[:, ok], p["fs_hz"], top, per).mean(axis=1)
    nb = band_noise(lb[:, ok], p["fs_hz"], top, per).mean(axis=1)
    d = nb - na
    change = float(d.mean())
    se = float(d.std(ddof=1) / np.sqrt(n))
    verdict = "FAIL" if change > MAX_SIGMAS * se else "PASS"
    return {"verdict": verdict, "cleaned": float(nb.mean()), "as_it_is": float(na.mean()),
            "change": change, "se": se, "frames": n, "lines": lines}


def load(path, system):
    """frames x samples of a decode."""
    p, dtype, _, _ = system_params(system)
    data = np.fromfile(path, dtype=dtype)
    count = data.size // p["frame_samples"]
    return data[: count * p["frame_samples"]].reshape(count, p["frame_samples"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("cleaned", help="the cleaned decode (.cvbs)")
    parser.add_argument("as_it_is", help="the decode with the RF as it is (.cvbs)")
    parser.add_argument("--ntsc", action="store_true", help="NTSC decodes (PAL by default)")
    args = parser.parse_args(argv)
    system = "NTSC" if args.ntsc else "PAL"
    r = compare(load(args.cleaned, system), load(args.as_it_is, system), system)
    if r["verdict"] == "SKIPPED":
        print(f"CLEANING NOISE: SKIPPED ({r['frames']} frames, {r['lines']} blank lines)")
        return 0
    print(f"CLEANING NOISE: {r['verdict']} (blank lines within {VIDEO_BAND_HZ[system] / 1e6:g} MHz: "
          f"cleaned {r['cleaned']:.3f} IRE, as it is {r['as_it_is']:.3f} IRE, "
          f"change {r['change']:+.4f} +- {r['se']:.4f}; {r['lines']} lines x {r['frames']} frames)")
    return 1 if r["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
