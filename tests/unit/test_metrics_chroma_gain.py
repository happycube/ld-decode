"""test_metrics_chroma_gain - unit tests for capture.chroma_gain metadata

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

Tests chroma_gain_to_nominal (from PR #1072 by vrunk11) and its SQLite
capture-table persistence in LDdecode.create_db_schema / build_sqlite_metadata.
Uses an in-memory SQLite database so no filesystem is touched.
"""

import sqlite3
import types

import numpy as np
import pytest

from lddecode.decoder import LDdecode
from lddecode.metrics import MIN_USABLE_BURST_IRE, chroma_gain_to_nominal

pytestmark = [pytest.mark.unit, pytest.mark.format]

NOMINAL = 20.0


def test_a_burst_at_nominal_needs_no_gain():
    assert chroma_gain_to_nominal([20.0] * 5, NOMINAL) == pytest.approx(1.0, abs=1e-12)


def test_a_low_burst_needs_the_ratio_of_nominal_to_the_burst():
    assert chroma_gain_to_nominal([15.0, 15.0, 15.0], NOMINAL) == pytest.approx(
        20.0 / 15.0, rel=1e-12
    )


def test_the_gain_follows_the_median_not_the_mean():
    levels = [15.0, 15.0, 15.0, 15.0, 60.0]

    assert chroma_gain_to_nominal(levels, NOMINAL) == pytest.approx(
        20.0 / 15.0, rel=1e-12
    )


@pytest.mark.parametrize(
    "unusable", [None, float("nan"), float("inf"), 0.0, MIN_USABLE_BURST_IRE]
)
def test_a_field_without_a_usable_burst_is_ignored(unusable):
    levels = [16.0, unusable, 16.0]

    assert chroma_gain_to_nominal(levels, NOMINAL) == pytest.approx(
        20.0 / 16.0, rel=1e-12
    )


def test_no_usable_burst_gives_no_gain():
    assert chroma_gain_to_nominal([], NOMINAL) is None
    assert chroma_gain_to_nominal([None, float("nan"), 1.0], NOMINAL) is None


def test_the_nominal_level_is_the_systems_own():
    ntsc = chroma_gain_to_nominal([15.0], 20.0)
    pal = chroma_gain_to_nominal([15.0], 21.5)

    assert pal / ntsc == pytest.approx(21.5 / 20.0, rel=1e-12)


def test_an_array_of_levels_is_accepted_and_left_alone():
    levels = np.array([15.0, np.nan, 15.0], dtype=np.float64)

    assert chroma_gain_to_nominal(levels, NOMINAL) == pytest.approx(
        20.0 / 15.0, rel=1e-12
    )
    assert np.isnan(levels[1])


def _sqlite_decoder_stub(chroma_record, burst_ire=20.0):
    rf = types.SimpleNamespace(
        system="NTSC",
        SysParams={
            "outfreq": 14.3181818,
            "activeVideoUS": (9.4, 62.6),
            "outlinelen": 910,
            "colorBurstUS": (5.3, 7.8),
            "burst_ire": burst_ire,
            "fsc_mhz": 3.579545,
            "line_period": 63.555,
        },
        iretohz=lambda ire: 8.1e6 + ire * 1.7e4,
        inverse_mtf_log_db=lambda _hz: 1.67,
    )
    field = types.SimpleNamespace(
        rf=rf,
        outlinecount=263,
        hz_to_output=lambda hz: hz / 1e3,
    )
    conn = sqlite3.connect(":memory:")
    it = types.SimpleNamespace(
        dbconn=conn,
        rf=rf,
        fieldstack=[field],
        fieldinfo=[{"field": 1}],
        version="8.0.0:main:deadbeef",
        blackIRE=7.5,
        capture_id=None,
        analog_audio=44100,
        auto_chroma=False,
        _chroma_record=list(chroma_record),
    )
    it._cvbs_capture_notes = LDdecode._cvbs_capture_notes
    it._capture_notes = lambda notes: LDdecode._capture_notes(it, notes)
    it._chroma_gain = lambda: LDdecode._chroma_gain(it)
    LDdecode.create_db_schema(it)
    return it, conn


def test_sqlite_metadata_records_and_updates_chroma_gain():
    it, conn = _sqlite_decoder_stub([(16.0, 0.0), (16.0, 0.0)])
    try:
        LDdecode.build_sqlite_metadata(it)
        row = conn.execute(
            "SELECT chroma_gain, capture_notes FROM capture WHERE capture_id = ?",
            (it.capture_id,),
        ).fetchone()
        assert row[0] == pytest.approx(20.0 / 16.0, rel=1e-12)
        assert "chroma_gain_to_nominal=1.2500" in row[1]

        # Updating the capture row refreshes chroma_gain via ON CONFLICT.
        it._chroma_record.extend([(20.0, 0.0)] * 3)
        LDdecode.build_sqlite_metadata(it)
        updated = conn.execute(
            "SELECT chroma_gain FROM capture WHERE capture_id = ?",
            (it.capture_id,),
        ).fetchone()[0]
        assert updated == pytest.approx(1.0, abs=1e-12)
    finally:
        conn.close()


def test_sqlite_metadata_writes_null_chroma_gain_without_usable_burst():
    it, conn = _sqlite_decoder_stub([(None, 0.0), (2.0, 0.0)])
    try:
        LDdecode.build_sqlite_metadata(it)
        gain = conn.execute(
            "SELECT chroma_gain FROM capture WHERE capture_id = ?",
            (it.capture_id,),
        ).fetchone()[0]
        assert gain is None
    finally:
        conn.close()
