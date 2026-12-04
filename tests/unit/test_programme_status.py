"""Unit tests for the VBI programme status code (IEC 60856 / 60857
Appendix C): whether a disc's analogue audio is CX encoded, and which
analogue audio channels it carries.

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

The words are the ones read from the test captures: dolby-surround (CX on),
domesday-ds2 and jason-testpattern (audio subcarriers off; the cleaning's
crosstalk check finds no carrier on either), domesday-ds1 (mono),
industrial-lv (bilingual), ggv1069 (stereo).
"""

import logging
from types import SimpleNamespace

import pytest

from lddecode import utils_logging as logs
from lddecode.decoder import LDdecode, describe_programme_status, programme_status

pytestmark = [pytest.mark.unit, pytest.mark.decode]


def test_the_cx_flag_and_the_digits_are_read():
    assert programme_status(0x8DC000) == (True, 0x0, 0x0, 0x0)
    assert programme_status(0x8BA426) == (False, 0x4, 0x2, 0x6)


def test_other_words_are_not_a_programme_status():
    # A CAV picture number, a CLV time code, a CLV picture number, lead-in.
    for word in (0xF01234, 0xF0DD13, 0x8FE623, 0x88FFFF, 0x80EEEE, 0):
        assert programme_status(word) is None
    assert programme_status(None) is None


@pytest.mark.parametrize(
    "word, text",
    [
        (0x8DC000, "8DC000: CX on, analogue audio stereo"),
        (0x8BA800, "8BA800: CX off, analogue audio stereo"),
        (0x8BA41F, "8BA41F: CX off, analogue audio mono"),
        (0x8BA426, "8BA426: CX off, analogue audio subcarriers off"),
        (0x8BA039, "8BA039: CX off, analogue audio bilingual"),
        (0x8BA44B, "8BA44B: CX off, analogue audio mode 4 (future use)"),
    ],
)
def test_the_status_is_described_for_the_log(word, text):
    assert describe_programme_status(word) == text


def _decoder():
    return SimpleNamespace(programmeStatus=None, _status_seen=None)


def test_the_status_is_taken_once_two_frames_running_carry_it(monkeypatch, caplog):
    """One frame's word could be a misread: the status is the word two
    frames running carry, and a change is taken (and logged) the same way."""
    monkeypatch.setattr(logs, "logger", logging.getLogger("lddecode-test"))
    caplog.set_level(logging.INFO, logger="lddecode-test")
    d = _decoder()
    LDdecode._note_programme_status(d, [0x8BA426, 0xF01234, 0xF01234])
    assert d.programmeStatus is None
    LDdecode._note_programme_status(d, [None, 0xF01235, 0xF01235, 0x8BA426])
    assert d.programmeStatus == 0x8BA426
    # A frame without the code, or with a misread, changes nothing.
    LDdecode._note_programme_status(d, [None, 0xF01236, 0xF01236])
    LDdecode._note_programme_status(d, [0x8DC000])
    assert d.programmeStatus == 0x8BA426
    LDdecode._note_programme_status(d, [0x8DC000])
    assert d.programmeStatus == 0x8DC000
    assert [r.getMessage() for r in caplog.records] == [
        "VBI programme status 8BA426: CX off, analogue audio subcarriers off",
        "VBI programme status 8DC000: CX on, analogue audio stereo",
    ]
