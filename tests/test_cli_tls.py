"""
Tests for the TLS options of the config commands.
"""

import json

import pytest

from virtualizor_forwarding import cli as cli_module
from virtualizor_forwarding.api import VirtualizorClient
from virtualizor_forwarding.cli import CLI
from virtualizor_forwarding.config import ConfigManager

HTTPS_URL = "https://panel.example.test:4083/index.php"


@pytest.fixture
def app(tmp_path, monkeypatch):
    """CLI with a temporary config file and no update check."""
    monkeypatch.setattr(cli_module, "check_update_cached", lambda: (None, False))
    app = CLI()
    app._config_manager = ConfigManager(config_path=str(tmp_path / "config.json"))
    return app


def add(app, *extra, url=HTTPS_URL):
    """Run 'vf config add prod'."""
    return app.run(
        ["config", "add", "prod", "--url", url, "--key", "k", "--pass", "p", *extra]
    )


def tls(app):
    """Get the saved certificate setting."""
    return app._config_manager.load().hosts["prod"].get_tls_verify()


def test_add_checks_certificates_by_default(app, capsys):
    """No option means checking is on and there is no warning."""
    assert add(app) == 0
    assert tls(app) is True
    assert capsys.readouterr().err == ""


def test_add_insecure_warns(app, capsys):
    """--insecure is saved and warns on stderr, so --json output stays valid."""
    assert add(app, "--insecure") == 0
    assert tls(app) is False
    assert "prod" in capsys.readouterr().err


def test_add_ca_cert_saves_absolute_path(app, tmp_path, monkeypatch):
    """A relative path keeps working from other directories."""
    (tmp_path / "panel.pem").write_text("certificate")
    monkeypatch.chdir(tmp_path)
    assert add(app, "--ca-cert", "panel.pem") == 0
    assert tls(app) == str(tmp_path / "panel.pem")


def test_add_rejects_http(app):
    """http:// needs --insecure; nothing is saved without it."""
    url = "http://panel.example.test:4082/index.php"
    assert add(app, url=url) == 1
    assert app._config_manager.list_hosts() == []
    assert add(app, "--insecure", url=url) == 0


def test_add_rejects_missing_ca_cert(app):
    """A CA file that does not exist is not saved."""
    assert add(app, "--ca-cert", "/does/not/exist.pem") == 1
    assert app._config_manager.list_hosts() == []


def test_set_tls(app, tmp_path):
    """An existing host can be changed without entering the credentials again."""
    ca_cert = tmp_path / "panel.pem"
    ca_cert.write_text("certificate")
    add(app)
    assert app.run(["config", "set-tls", "prod", "--ca-cert", str(ca_cert)]) == 0
    assert tls(app) == str(ca_cert)
    assert app.run(["config", "set-tls", "prod", "--insecure"]) == 0
    assert tls(app) is False
    assert app.run(["config", "set-tls", "prod", "--verify"]) == 0
    assert tls(app) is True


def test_set_tls_rejects_invalid_change(app):
    """A rejected change leaves the saved setting alone."""
    add(app, "--insecure", url="http://panel.example.test:4082/index.php")
    assert app.run(["config", "set-tls", "prod", "--verify"]) == 1
    assert tls(app) is False


def test_set_tls_unknown_host(app):
    """Unknown hosts give an error."""
    assert app.run(["config", "set-tls", "missing", "--insecure"]) == 1


def test_all_hosts_json_stays_valid(app, capsys, monkeypatch):
    """The warning goes to stderr, not into the JSON on stdout."""
    monkeypatch.setattr(VirtualizorClient, "list_vms", lambda self: [])
    add(app, "--insecure")
    capsys.readouterr()
    app.run(["vm", "list", "--all-hosts", "--json"])
    captured = capsys.readouterr()
    assert "certificate checking is off" in captured.err
    assert "certificate checking is off" not in captured.out
    assert json.loads(captured.out[captured.out.rindex("[") :]) == []
