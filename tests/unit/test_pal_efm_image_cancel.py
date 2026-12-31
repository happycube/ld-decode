"""Unit tests for the PAL EFM image canceller.

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

Where a PAL disc carries EFM in place of the analog audio carriers, the pits
hold it summed and hard-limited with the video carrier fv, so the RF holds
its mirror image about fv and the demod a copy at fv - f for every f in the
EFM's band.  RFDecode.pal_efm_image_cancel fits that copy to the EFM's own
waveform, through a short filter that may follow the video level.

All signals are synthetic.
"""

import types

import numpy as np
import pytest

from lddecode.filters import efm_image_line, efm_image_project
from lddecode.rfdecode import RFDecode

pytestmark = [pytest.mark.unit, pytest.mark.dsp]

RF_FS = 40e6
BL = 32768
L = BL // 2          # the half-rate demod's lattice
IRE0, HZ_IRE = 7.1e6, 8e5 / 100
KEPT = slice(1024, None)


def _stub():
    return types.SimpleNamespace(
        SysParams={"ire0": IRE0, "hz_ire": HZ_IRE},
        blocklen=BL, freq_hz=RF_FS, blockcut=1024, blockcut_end=0,
        **{name: getattr(RFDecode, name) for name in dir(RFDecode)
           if name.startswith(("IMAGE_CANCEL_", "IMAGE_EFM_"))})


def _efm(rng):
    """A two-level run-length waveform on the RF lattice, runs of 3 to 11
    channel bits of 4.3218 MHz: the EFM as the pits carry it."""
    edges = np.cumsum(rng.integers(3, 12, BL)) * RF_FS / 4.3218e6
    return np.where(np.searchsorted(edges, np.arange(BL)) % 2, 1.0, -1.0)


def _video(rng):
    """The video carrier's phasor, frequency and level on the demod's
    lattice: a line-rate ramp between 10 and 70 IRE."""
    t = np.arange(L) * 2 / RF_FS
    level = 0.4 + 0.3 * np.sin(2 * np.pi * 15625.0 * t + rng.uniform(0, 6))
    fv = IRE0 + 100 * HZ_IRE * level
    return np.exp(2j * np.pi * np.cumsum(fv) * (2 / RF_FS)), fv, level


def _analytic(x):
    """x's analytic signal, 60 kHz to 2 MHz, on the demod's lattice."""
    X = np.fft.fft(x)
    f = np.fft.fftfreq(BL, 1 / RF_FS)
    X[(f < 60e3) | (f > 2.0e6)] = 0
    return np.fft.ifft(X)[::2]


def _image(efm, pv, level, c0, c1, delay=1):
    """Re(w(level) pv conj(E)), E late by delay samples."""
    e = np.roll(_analytic(efm), delay)
    return np.real((c0 + c1 * level) * pv * np.conj(e))


def _rms(x):
    return np.sqrt(np.mean(x[KEPT] ** 2))


def _cancel(efm, pv, demod, rng, stub=None):
    X = np.fft.rfft(30.0 * efm + rng.normal(0, 1.0, BL)).astype(np.complex64)
    before = demod.copy()
    line = RFDecode.pal_efm_image_cancel(stub or _stub(), X, pv, demod)
    np.testing.assert_array_equal(demod, before)
    return line


def test_a_level_dependent_efm_image_is_removed():
    rng = np.random.default_rng(1)
    efm = _efm(rng)
    pv, fv, level = _video(rng)
    image = _image(efm, pv, level, 9000 * np.exp(0.7j), -5000 + 2000j)
    clean = fv + rng.normal(0, 3000, L)

    line = _cancel(efm, pv, clean + image, rng)

    assert line is not None and line.dtype == np.float32
    # what is left of the image, against what was there
    assert _rms(line - image) < 0.2 * _rms(image)


def test_without_efm_there_is_no_line():
    rng = np.random.default_rng(2)
    pv, fv, _ = _video(rng)

    assert _cancel(np.zeros(BL), pv, fv + rng.normal(0, 3000, L), rng) is None


def test_efm_that_leaves_no_image_gives_no_line():
    """The EFM is in the RF but its image is not in the demod: nothing is
    explained beyond what the fit explains off frequency."""
    rng = np.random.default_rng(3)
    efm = _efm(rng)
    pv, fv, _ = _video(rng)

    assert _cancel(efm, pv, fv + rng.normal(0, 3000, L), rng) is None


def test_a_silent_band_gives_no_line():
    pv, fv, _ = _video(np.random.default_rng(4))

    assert RFDecode.pal_efm_image_cancel(
        _stub(), np.zeros(BL // 2 + 1, np.complex64), pv, fv.copy()) is None


def test_picture_detail_in_the_fit_band_is_left_alone():
    """A 6.0 MHz picture tone in the fit band, on top of a real image,
    keeps its amplitude."""
    rng = np.random.default_rng(5)
    efm = _efm(rng)
    pv, fv, level = _video(rng)
    th = np.arange(L) * 2 / RF_FS
    demod = (fv + 20000 * np.cos(2 * np.pi * 6.0e6 * th)
             + rng.normal(0, 3000, L)
             + _image(efm, pv, level, 9000, 0))

    line = _cancel(efm, pv, demod, rng)

    assert line is not None
    probe = np.exp(-2j * np.pi * 6.0e6 * th[KEPT])
    # the tone's share of the line taken out, against its amplitude
    assert 2 * np.abs(np.mean(line[KEPT] * probe)) < 0.02 * 20000


def test_a_dropout_burst_does_not_steer_the_fit():
    rng = np.random.default_rng(6)
    efm = _efm(rng)
    pv, fv, level = _video(rng)
    image = _image(efm, pv, level, 9000, 3000j)
    demod = fv + rng.normal(0, 3000, L) + image
    demod[6000:6060] += rng.normal(0, 2e6, 60)

    line = _cancel(efm, pv, demod, rng)

    assert line is not None
    assert _rms(line - image) < 0.25 * _rms(image)


def test_a_block_of_one_level_still_fits_its_image():
    rng = np.random.default_rng(7)
    efm = _efm(rng)
    fv = np.full(L, IRE0 + 1.0)
    pv = np.exp(2j * np.pi * np.cumsum(fv) * (2 / RF_FS))
    image = _image(efm, pv, np.zeros(L), 9000, 0)

    line = _cancel(efm, pv, fv + rng.normal(0, 3000, L) + image, rng)

    assert line is not None and np.all(np.isfinite(line))
    assert _rms(line - image) < 0.2 * _rms(image)


def test_a_change_of_block_geometry_is_not_fitted_with_stale_constants():
    rng = np.random.default_rng(8)
    efm = _efm(rng)
    pv, fv, level = _video(rng)
    demod = fv + _image(efm, pv, level, 9000, 0)
    X = np.fft.rfft(30.0 * efm).astype(np.complex64)

    reused = _stub()
    RFDecode.pal_efm_image_cancel(reused, X, pv, demod)
    fresh = _stub()
    for stub in (reused, fresh):
        stub.blockcut, stub.blockcut_end = 2048, 512
    np.testing.assert_array_equal(
        RFDecode.pal_efm_image_cancel(reused, X, pv, demod),
        RFDecode.pal_efm_image_cancel(fresh, X, pv, demod))


def test_the_kernels_match_the_model_written_out():
    """The fused passes against the basis built in full, wrap at the block's
    ends and rejected samples included."""
    rng = np.random.default_rng(9)
    n, lag, start, stop = 256, 4, 16, 256

    def noise(m):
        return (rng.normal(size=m) + 1j * rng.normal(size=m)).astype(np.complex64)

    sig, efm = noise(n), noise(n)
    sig[100] = 50
    pv = np.exp(1j * rng.uniform(0, 6, n)).astype(np.complex64)
    e1, e2 = (np.exp(1j * w * np.arange(stop - start)).astype(np.complex64)
              for w in (0.3, -0.4))
    x = rng.uniform(-1, 1, n).astype(np.float32)
    basis = np.array([pv * np.conj(np.roll(efm, d)) * x ** m
                      for d in (-lag, 0, lag) for m in range(3)])

    y, G = efm_image_project(sig, pv, efm, lag, x, start, stop, 100.0, e1, e2)

    q = basis[:, start:stop]
    s = sig[start:stop]
    keep = np.abs(s) ** 2 <= 100.0
    assert not keep.all()
    want = [np.conj(q) @ (s * keep * e) for e in (1.0, e1, e2)]
    np.testing.assert_allclose(y, want, atol=1e-3)
    np.testing.assert_allclose(G, np.conj(q * keep) @ q.T, atol=1e-3)

    c = noise(9).astype(np.complex128)
    np.testing.assert_allclose(efm_image_line(pv, efm, lag, x, c),
                               np.real(c @ basis), atol=1e-4)
