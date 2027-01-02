"""test_decoder_agc - unit tests for pooled white-level AGC in LDdecode._adjust_agc

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

Verifies that _adjust_agc recovers from a bad or missing initial white level
by pooling measured 100 IRE frequencies, while keeping steady-state output
stable against single-field white glitches, missing white references, and
mid-decode rate limits.
"""

import logging
import types

import pytest

from lddecode import utils_logging as logs
from lddecode.decoder import LDdecode

pytestmark = [pytest.mark.unit, pytest.mark.decode]

# NTSC-like nominal FM frequencies (Hz): 0 IRE = 8.1 MHz, 17 kHz/IRE, sync = -40 IRE.
IRE0_NOM = 8_100_000.0
HZ_IRE_NOM = 17_000.0
VSYNC_NOM = -40.0
BYTES_PER_FIELD = 1000


def _ire_hz(ire: float) -> float:
    return IRE0_NOM + ire * HZ_IRE_NOM


def _make_decoder(monkeypatch, fields_written=0):
    monkeypatch.setattr(logs, "logger", logging.getLogger("test-decoder-agc"))
    dp = {
        "ire0": IRE0_NOM,
        "hz_ire": HZ_IRE_NOM,
        "vsync_ire": VSYNC_NOM,
    }
    rf = types.SimpleNamespace(
        DecoderParams=dp,
        hztoire=lambda hz: (hz - dp["ire0"]) / dp["hz_ire"],
        iretohz=lambda ire: dp["ire0"] + dp["hz_ire"] * ire,
    )
    it = types.SimpleNamespace(
        useAGC=True,
        rf=rf,
        fields_written=fields_written,
        fieldinfo=[],
        bytes_per_field=BYTES_PER_FIELD,
        _agc_white_samples=[],
        _agc_white_last_adopt=None,
        AGC_WHITE_KEEP=LDdecode.AGC_WHITE_KEEP,
        AGC_WHITE_MIN_SAMPLES=LDdecode.AGC_WHITE_MIN_SAMPLES,
        AGC_WHITE_MAX_AGE_FIELDS=LDdecode.AGC_WHITE_MAX_AGE_FIELDS,
        AGC_WHITE_MIN_ADOPT_FIELDS=LDdecode.AGC_WHITE_MIN_ADOPT_FIELDS,
        AGC_WHITE_ACCEPTABLE_DIFF=LDdecode.AGC_WHITE_ACCEPTABLE_DIFF,
    )
    it.adjust = lambda field, redo=False: LDdecode._adjust_agc(it, field, redo)
    return it


def _field(index, sync_ire, ire0_ire, white_ire, *, has_white=True, it=None):
    if has_white:
        white_hz = _ire_hz(white_ire)
    else:
        white_hz = it.rf.iretohz(100.0) if it is not None else _ire_hz(100.0)
    return types.SimpleNamespace(
        isFirstField=True,
        sync_confidence=100,
        readloc=index * BYTES_PER_FIELD,
        precomputed_levels=(_ire_hz(sync_ire), _ire_hz(ire0_ire), white_hz, has_white),
    )


def test_bad_initial_white_level_is_corrected_once_pool_fills(monkeypatch):
    """If field 0 locks AGC with a bad white reading (108 IRE), later clean
    100 IRE readings outvote it via the pooled median and fix hz_ire."""
    it = _make_decoder(monkeypatch, fields_written=0)

    # Field 0: blanking shifted by +2 IRE triggers initial AGC, but white is corrupted (108 IRE).
    assert it.adjust(_field(0, -38.0, 2.0, 108.0)) is True
    assert it.rf.DecoderParams["hz_ire"] == pytest.approx(
        (_ire_hz(108.0) - _ire_hz(2.0)) / 100.0
    )

    # Field 2: second sample still below AGC_WHITE_MIN_SAMPLES (3); holds steady.
    assert it.adjust(_field(2, -38.0, 2.0, 100.0)) is False

    # Field 4: third sample reaches the median (100 IRE), correcting hz_ire and vsync_ire.
    assert it.adjust(_field(4, -38.0, 2.0, 100.0)) is True
    assert it.rf.DecoderParams["ire0"] == pytest.approx(_ire_hz(2.0))
    assert it.rf.DecoderParams["hz_ire"] == pytest.approx(
        (_ire_hz(100.0) - _ire_hz(2.0)) / 100.0
    )
    assert it.rf.hztoire(_ire_hz(100.0)) == pytest.approx(100.0, abs=1e-9)

    # Field 6: settled, no further adjustment.
    assert it.adjust(_field(6, -38.0, 2.0, 100.0)) is False


def test_missing_initial_white_is_not_pooled_and_later_white_corrects_scale(monkeypatch):
    """Fields with no measured white (has_white=False) never pollute the pool,
    so real white readings arriving later correct hz_ire."""
    it = _make_decoder(monkeypatch, fields_written=0)

    # Field 0: blanking triggers AGC, white missing (falls back to current 100 IRE).
    assert it.adjust(_field(0, -38.0, 2.0, 100.0, has_white=False, it=it)) is True
    assert it._agc_white_samples == []

    # Three fields arrive with real white at 104 IRE; pool reaches 3 and corrects hz_ire.
    assert it.adjust(_field(2, -38.0, 2.0, 104.0)) is False
    assert it.adjust(_field(4, -38.0, 2.0, 104.0)) is False
    assert it.adjust(_field(6, -38.0, 2.0, 104.0)) is True
    assert it.rf.hztoire(_ire_hz(104.0)) == pytest.approx(100.0, abs=1e-9)


def test_off_nominal_white_triggers_even_when_black_and_sync_are_nominal(monkeypatch):
    it = _make_decoder(monkeypatch, fields_written=0)

    assert it.adjust(_field(0, -40.0, 0.0, 103.0)) is False
    assert it.adjust(_field(2, -40.0, 0.0, 103.0)) is False
    assert it.adjust(_field(4, -40.0, 0.0, 103.0)) is True
    assert it.rf.hztoire(_ire_hz(103.0)) == pytest.approx(100.0, abs=1e-9)


def test_small_code_slice_white_offset_during_calibration_does_not_trigger(monkeypatch):
    """VBI code slices can sit ~1-1.5 IRE below solid VITS white; during
    calibration (fields_written=0), white-only moves still use the 2 IRE
    dead-band so healthy discs are not rescaled onto code-slice bias."""
    it = _make_decoder(monkeypatch, fields_written=0)

    for idx in range(0, 12, 2):
        assert it.adjust(_field(idx, -40.0, 0.0, 98.5)) is False
    assert it.rf.DecoderParams["hz_ire"] == pytest.approx(HZ_IRE_NOM)


def test_disc_without_white_references_never_triggers_on_white(monkeypatch):
    it = _make_decoder(monkeypatch, fields_written=0)

    for idx in range(0, 12, 2):
        assert it.adjust(_field(idx, -40.0, 0.0, 100.0, has_white=False, it=it)) is False
    assert it._agc_white_samples == []


def test_single_field_white_glitch_mid_decode_does_not_move_agc(monkeypatch):
    """A one-field white spike neither triggers a redo nor corrupts hz_ire
    even if blanking shifts on the same field."""
    it = _make_decoder(monkeypatch, fields_written=10)

    for idx in range(0, 10, 2):
        assert it.adjust(_field(idx, -40.0, 0.0, 100.0)) is False

    # Isolated 109 IRE white glitch alone: ignored by median.
    assert it.adjust(_field(10, -40.0, 0.0, 109.0)) is False
    assert it.rf.DecoderParams["hz_ire"] == pytest.approx(HZ_IRE_NOM)

    # Blanking jump on a glitchy-white field: uses pooled median (100 IRE), not 109 IRE.
    assert it.adjust(_field(12, -37.0, 3.0, 109.0)) is True
    assert it.rf.DecoderParams["hz_ire"] == pytest.approx(
        (_ire_hz(100.0) - _ire_hz(3.0)) / 100.0
    )


def test_committed_white_only_adjustments_respect_deadband_and_rate_limit(monkeypatch):
    """Once writing has begun, white-only adjustments need > 2 IRE drift and
    are rate-limited to at most once every AGC_WHITE_MIN_ADOPT_FIELDS fields."""
    it = _make_decoder(monkeypatch, fields_written=10)

    # 1.5 IRE white drift is within the 2 IRE committed dead-band: no move.
    for idx in range(0, 10, 2):
        assert it.adjust(_field(idx, -40.0, 0.0, 101.5)) is False

    # Sustained 4 IRE drift exceeds 2 IRE: adopts once median crosses.
    moved = [it.adjust(_field(idx, -40.0, 0.0, 104.0)) for idx in range(10, 30, 2)]
    assert moved.count(True) == 1
    first_adopt = it._agc_white_last_adopt
    assert first_adopt is not None

    # Another sustained 4 IRE shift right after (within 100 fields): rate-limited.
    idx_start = first_adopt // BYTES_PER_FIELD + 2
    for idx in range(idx_start, idx_start + 30, 2):
        assert it.adjust(_field(idx, -40.0, 0.0, 108.0)) is False

    # Past the 100-field rate limit: allowed to adopt again.
    later = first_adopt // BYTES_PER_FIELD + LDdecode.AGC_WHITE_MIN_ADOPT_FIELDS
    assert it.adjust(_field(later, -40.0, 0.0, 108.0)) is True
    assert it.rf.hztoire(_ire_hz(108.0)) == pytest.approx(100.0, abs=1e-9)


def test_redoing_same_field_replaces_pool_entry_instead_of_duplicating(monkeypatch):
    it = _make_decoder(monkeypatch, fields_written=0)

    it.adjust(_field(0, -40.0, 0.0, 105.0))
    it.adjust(_field(0, -40.0, 0.0, 105.0))
    it.adjust(_field(0, -40.0, 0.0, 105.0))
    assert len(it._agc_white_samples) == 1


def test_stale_white_samples_age_out(monkeypatch):
    it = _make_decoder(monkeypatch, fields_written=10)

    for idx in (0, 2, 4):
        it.adjust(_field(idx, -40.0, 0.0, 100.0))
    assert len(it._agc_white_samples) == 3

    # Jump past AGC_WHITE_MAX_AGE_FIELDS: old readings expire.
    far = LDdecode.AGC_WHITE_MAX_AGE_FIELDS + 10
    assert it.adjust(_field(far, -40.0, 0.0, 105.0)) is False
    assert len(it._agc_white_samples) == 1


def test_non_positive_hz_ire_does_not_divide_by_zero_or_corrupt_params(monkeypatch):
    it = _make_decoder(monkeypatch, fields_written=0)

    # Pathological: ire0_hz == ire100_hz -> hz_ire == 0.
    bad = types.SimpleNamespace(
        isFirstField=True,
        sync_confidence=100,
        readloc=0,
        precomputed_levels=(_ire_hz(-40.0), _ire_hz(100.0), _ire_hz(100.0), True),
    )
    assert it.adjust(bad) is False
    assert it.rf.DecoderParams["hz_ire"] == pytest.approx(HZ_IRE_NOM)
