"""Unit tests for the warning a stacked decode prints.

SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileCopyrightText: 2026 ld-decode contributors

Nothing checks that the captures of a stack are reads of one glass master:
two masters of a title carry the same pictures but not the same FM, and
their RF averaged doubles the edges.  So a stacked decode says so when it
starts.  The stacked source is a stand-in that stops the run right after,
before anything is read or written.
"""

import pytest

from lddecode import main as ldmain

pytestmark = [pytest.mark.unit]


class _Stop(Exception):
    pass


def _run(monkeypatch, argv):
    def stop(*_args, **_kwargs):
        raise _Stop()

    # The log file is the first thing main writes, after the warning.
    monkeypatch.setattr(ldmain, "init_logging", stop)
    with pytest.raises((_Stop, SystemExit)):
        ldmain.main(argv)


def test_a_stack_warns_that_its_captures_must_share_one_master(monkeypatch, capsys):
    _run(monkeypatch, ["--tbc_mode", "read", "-i", "a.ldf", "-i", "b.ldf", "-o", "out"])

    assert "same glass master" in capsys.readouterr().err


def test_a_single_capture_does_not(monkeypatch, capsys):
    _run(monkeypatch, ["--tbc_mode", "read", "-i", "a.ldf", "-o", "out"])

    assert "glass master" not in capsys.readouterr().err
