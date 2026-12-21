"""Host and port settings (settings.py) and refusing a port another program uses."""

import json
import socket

import pytest

from cardwright import server, settings


def test_defaults_written_on_first_run(tmp_path):
    assert settings.load(tmp_path) == settings.DEFAULTS
    assert json.loads((tmp_path / "settings.json").read_text())["port"] != 8765  # AnkiConnect's port


def test_only_loopback(tmp_path):
    (tmp_path / "settings.json").write_text('{"host": "0.0.0.0", "port": 9000}')
    with pytest.raises(settings.SettingsError):
        settings.load(tmp_path)
    assert settings.check_address("127.0.0.2", 9000) == ("127.0.0.2", 9000)
    with pytest.raises(settings.SettingsError):
        settings.check_address("127.0.0.1", 80)


def test_taken_port_moves_up():
    other = socket.socket()
    other.bind(("127.0.0.1", 0))
    other.listen()
    taken = other.getsockname()[1]
    try:
        s = server.bind("127.0.0.1", taken)
        assert s is not None and s.server_address[1] > taken
        s.server_close()
    finally:
        other.close()


def test_port_in_use_is_refused():
    other = socket.socket()  # another program on the port, as AnkiConnect was
    other.bind(("127.0.0.1", 0))
    other.listen()
    try:
        with pytest.raises(OSError):
            server.Server(("127.0.0.1", other.getsockname()[1]), server.Handler)
    finally:
        other.close()
