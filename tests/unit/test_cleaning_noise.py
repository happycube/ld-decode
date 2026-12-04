"""
test_cleaning_noise - whether the RF cleaning added noise to a decode

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

analysis/cleaning_noise.py compares two decodes of one cut on their blank
lines, within the video band, frame by frame.  The cases that matter: more
noise in the picture's band fails, less passes, and what sits above the
band (steady lines no monitor shows) is not counted either way.

No file is read: the frames are synthetic arrays.
"""

import numpy as np
import pytest

import cleaning_noise as cn

pytestmark = [pytest.mark.unit, pytest.mark.vits]

SYSTEM = "PAL"
P, _, BLANK, WHITE = cn.system_params(SYSTEM)
PER_IRE = (WHITE - BLANK) / 100.0
FS = P["fs_hz"]


def _frames(rng, count, noise_ire, tone_hz=None, tone_ire=0.0):
    """Blank frames: blanking plus white noise of `noise_ire` rms within the
    video band, and optionally a steady tone of `tone_ire` amplitude."""
    n = P["frame_samples"]
    t = np.arange(n) / FS
    out = np.empty((count, n))
    for k in range(count):
        white = rng.normal(size=n)
        spec = np.fft.rfft(white)
        spec[np.fft.rfftfreq(n, 1.0 / FS) >= 5.0e6] = 0.0
        x = np.fft.irfft(spec, n)
        x *= noise_ire / x.std()
        if tone_hz:
            x += tone_ire * np.cos(2 * np.pi * tone_hz * t + 0.3 * k)
        out[k] = BLANK + PER_IRE * x
    return out


def test_more_noise_in_the_band_fails():
    rng = np.random.default_rng(1)
    as_it_is = _frames(rng, 6, 1.0)
    cleaned = as_it_is + PER_IRE * 0.3 * (_frames(rng, 6, 1.0) - BLANK) / PER_IRE

    r = cn.compare(cleaned, as_it_is, SYSTEM)

    assert r["verdict"] == "FAIL"
    assert r["change"] > 0.0


def test_less_noise_passes():
    rng = np.random.default_rng(2)
    clean = _frames(rng, 6, 1.0)
    interference = _frames(rng, 6, 0.5) - BLANK
    r = cn.compare(clean, clean + interference, SYSTEM)

    assert r["verdict"] == "PASS"
    assert r["change"] < 0.0


def test_lines_above_the_video_band_are_not_counted():
    """A steady line at 7 MHz, as some PAL cuts carry, taken out or left
    in, does not move the measure."""
    rng = np.random.default_rng(3)
    base = _frames(rng, 6, 1.0)
    with_tone = base + PER_IRE * 3.0 * np.cos(
        2 * np.pi * 7.0e6 * np.arange(P["frame_samples"]) / FS)

    r = cn.compare(base, with_tone, SYSTEM)

    assert abs(r["change"]) < 1e-3


def test_without_blank_lines_it_says_so():
    rng = np.random.default_rng(4)
    bright = _frames(rng, 3, 1.0) + 50.0 * PER_IRE

    r = cn.compare(bright, bright, SYSTEM)

    assert r["verdict"] == "SKIPPED"
