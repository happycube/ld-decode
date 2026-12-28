"""Unit test for the log file handler's encoding.

init_logging opened its log file without an encoding, so on Windows it used the
system code page. Debug lines from decoding contain U+2192, which cp1252 cannot
encode, so logging dropped them with UnicodeEncodeError. The file handler now
opens the log as UTF-8. FileHandler is replaced here so the test touches no
filesystem.
"""

import logging

import pytest

from lddecode import utils_logging

pytestmark = [pytest.mark.unit]


@pytest.fixture
def clean_logger():
    logger = logging.getLogger("lddecode")
    before = list(logger.handlers)
    yield logger
    for handler in list(logger.handlers):
        if handler not in before:
            logger.removeHandler(handler)
            handler.close()


def test_log_file_handler_is_opened_as_utf8(clean_logger, monkeypatch):
    created = []

    class FakeFileHandler(logging.Handler):
        def __init__(self, filename, mode="a", encoding=None, delay=False, errors=None):
            super().__init__()
            self.filename = filename
            self.encoding = encoding
            created.append(self)

    def no_unlink(filename):
        raise FileNotFoundError(filename)

    monkeypatch.setattr(utils_logging.logging, "FileHandler", FakeFileHandler)
    monkeypatch.setattr(utils_logging.os, "unlink", no_unlink)

    utils_logging.init_logging("ld-decode-test.log")

    assert len(created) == 1
    assert created[0].encoding == "utf-8"
