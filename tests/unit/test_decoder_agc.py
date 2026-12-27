"""Unit tests for how the AGC adopts the levels it measures.

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

The levels in force (ire0, hz_ire, vsync_ire) are compared with those
measured on a field.  Only a white area measures the gain: a wrong hz_ire
does not show in sync or 0 IRE, because vsync_ire is derived with it.
"""

import types

import pytest

from lddecode.decoder import LDdecode
from lddecode.params import SysParams_PAL
from lddecode.rfdecode import RFDecode

pytestmark = [pytest.mark.unit]

# A PAL disc: 0 IRE, Hz per IRE and sync depth in IRE
BLANK, GAIN, SYNC_IRE = 7.085e6, 7870.0, -43.0
NOMINAL_GAIN = SysParams_PAL["hz_ire"]


def decoder(ire0, hz_ire=NOMINAL_GAIN, vsync_ire=SysParams_PAL["vsync_ire"],
            fields_written=0):
    rf = types.SimpleNamespace(
        DecoderParams={"ire0": ire0, "hz_ire": hz_ire, "vsync_ire": vsync_ire})
    rf._params = types.MethodType(RFDecode._params, rf)
    rf.hztoire = types.MethodType(RFDecode.hztoire, rf)
    it = types.SimpleNamespace(rf=rf, useAGC=True, fieldinfo=[],
                               fields_written=fields_written,
                               _agc_white_measured=False)
    it.adjust = types.MethodType(LDdecode._adjust_agc, it)
    return it


def field(white=False, white_hz=BLANK + 100 * GAIN):
    return types.SimpleNamespace(
        isFirstField=True, sync_confidence=100,
        precomputed_levels=(BLANK + SYNC_IRE * GAIN, BLANK,
                            white_hz if white else None))


@pytest.mark.parametrize("guess", [6.80e6, 7.28e6])
def test_a_field_without_white_does_not_change_the_gain(guess):
    """0 IRE guessed on the noise before the first field says nothing about
    the gain (counting 100 IRE from it gave 5150 and 9950 Hz/IRE here)."""
    it = decoder(ire0=guess)

    assert it.adjust(field(), False)
    assert it.rf.DecoderParams["ire0"] == BLANK
    assert it.rf.DecoderParams["hz_ire"] == NOMINAL_GAIN


def test_the_first_white_corrects_a_gain_that_was_never_measured():
    it = decoder(ire0=BLANK, hz_ire=5400.0, vsync_ire=SYNC_IRE * GAIN / 5400.0)
    assert not it.adjust(field(), False)

    assert it.adjust(field(white=True), False)
    assert it.rf.DecoderParams["hz_ire"] == pytest.approx(GAIN, rel=1e-9)
    assert it.rf.DecoderParams["vsync_ire"] == pytest.approx(SYNC_IRE, rel=1e-9)
    assert not it.adjust(field(white=True), False)


def test_a_first_white_within_tolerance_leaves_written_levels_alone():
    it = decoder(ire0=BLANK, vsync_ire=SYNC_IRE * GAIN / NOMINAL_GAIN,
                 fields_written=10)

    assert not it.adjust(field(white=True), False)
    assert it.rf.DecoderParams["hz_ire"] == NOMINAL_GAIN


def test_a_measured_gain_does_not_follow_later_white_areas():
    """Code slices and white bars differ by a few IRE from field to field."""
    it = decoder(ire0=BLANK, hz_ire=GAIN, vsync_ire=SYNC_IRE)
    assert not it.adjust(field(white=True), False)

    assert not it.adjust(field(white=True, white_hz=BLANK + 104 * GAIN), False)
    assert it.rf.DecoderParams["hz_ire"] == GAIN
