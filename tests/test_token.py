"""Token discovery order, and the promise that the token itself is never printed."""

import os

import pytest

from miro_api import MiroClient, resolve_token

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")


def write_token(path, value, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value)
    path.chmod(mode)
    return path


def test_sources_are_tried_in_documented_order(isolated_environment, monkeypatch, tmp_path):
    env = isolated_environment
    assert resolve_token() == (None, None)

    home_file = write_token(env.home / ".miro" / "token", "from-home\n")
    assert resolve_token() == ("from-home", f"file:{home_file}")

    write_token(env.cwd / ".miro_token", "from-cwd\n")
    assert resolve_token()[0] == "from-cwd"

    named_file = write_token(tmp_path / "named", "from-named-file")
    monkeypatch.setenv("MIRO_TOKEN_FILE", str(named_file))
    assert resolve_token() == ("from-named-file", f"file:{named_file}")

    monkeypatch.setenv("MIRO_TOKEN", " from-env ")
    assert resolve_token() == ("from-env", "env:MIRO_TOKEN")


def test_blank_sources_are_skipped(isolated_environment, monkeypatch):
    monkeypatch.setenv("MIRO_TOKEN", "   ")
    write_token(isolated_environment.cwd / ".miro_token", "\n")
    write_token(isolated_environment.home / ".miro" / "token", "from-home")
    assert resolve_token()[0] == "from-home"


def test_explicit_token_wins(monkeypatch):
    monkeypatch.setenv("MIRO_TOKEN", "from-env")
    client = MiroClient(token="explicit")
    assert (client.token, client.token_source) == ("explicit", "argument")


def test_missing_token_explains_how_to_get_one():
    with pytest.raises(SystemExit, match="No Miro token found"):
        MiroClient()


def test_dry_run_needs_no_token():
    assert MiroClient(dry_run=True).token is None


@posix_only
def test_warns_about_readable_token_file_without_leaking_it(isolated_environment, capsys):
    write_token(isolated_environment.cwd / ".miro_token", "s3cret", mode=0o644)
    assert resolve_token()[0] == "s3cret"
    err = capsys.readouterr().err
    assert "chmod 600" in err
    assert "s3cret" not in err


@posix_only
def test_private_token_file_gives_no_warning(isolated_environment, capsys):
    write_token(isolated_environment.cwd / ".miro_token", "s3cret")
    resolve_token()
    assert capsys.readouterr().err == ""


def test_whoami_reports_the_source_but_not_the_token(miro, monkeypatch):
    monkeypatch.setenv("MIRO_TOKEN", "s3cret")
    miro.reply({"user": {"name": "Ada"}})
    info = MiroClient(base_url=miro.url).whoami()
    assert miro.last.path == "/v1/oauth-token"
    assert info == {"user": {"name": "Ada"}, "token_source": "env:MIRO_TOKEN"}
