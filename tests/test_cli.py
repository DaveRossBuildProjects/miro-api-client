"""The command line: argument wiring, safety prompts, output and exit codes."""

import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import miro_api

SCRIPT = Path(miro_api.__file__).resolve()


@pytest.fixture
def cli(miro, monkeypatch, capsys):
    """Run the CLI in-process against the fake server and return its parsed stdout."""
    monkeypatch.setenv("MIRO_TOKEN", "test-token")
    monkeypatch.setattr(miro_api, "MiroClient", functools.partial(miro_api.MiroClient, base_url=miro.url))

    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["miro_api.py", *argv])
        miro_api.main()
        return json.loads(capsys.readouterr().out)

    return run


@pytest.fixture
def cli_error(cli, capsys):
    """Run a command that must fail, and return the message from its JSON error."""

    def run(*argv):
        with pytest.raises(SystemExit) as exc:
            cli(*argv)
        assert exc.value.code == 1
        out, err = capsys.readouterr()
        assert out == ""
        error = json.loads(err)
        assert error["error"] is True
        return error["message"]

    return run


# command line -> (HTTP method, path, query, JSON body)
COMMANDS = [
    ("whoami", ("GET", "/v1/oauth-token", {}, None)),
    ("board list --query q --team-id t", ("GET", "/v2/boards", {"query": "q", "team_id": "t", "limit": "20"}, None)),
    ("board get b=", ("GET", "/v2/boards/b%3D", {}, None)),
    (
        'board create --name N --description D --team-id t --policy {"p":1}',
        ("POST", "/v2/boards", {}, {"name": "N", "description": "D", "teamId": "t", "policy": {"p": 1}}),
    ),
    (
        'board update b --name N --description D --policy {"p":1} --team-id t --project-id s',
        (
            "PATCH",
            "/v2/boards/b",
            {},
            {"name": "N", "description": "D", "policy": {"p": 1}, "teamId": "t", "projectId": "s"},
        ),
    ),
    ("board rename b N", ("PATCH", "/v2/boards/b", {}, {"name": "N"})),
    (
        "board copy b --name N --description D --team-id t",
        ("PUT", "/v2/boards", {"copy_from": "b"}, {"name": "N", "description": "D", "teamId": "t"}),
    ),
    ("board copy-v1 b", ("POST", "/v1/boards/b/copy", {}, None)),
    ("board delete b --yes", ("DELETE", "/v2/boards/b", {}, None)),
    ("members list b", ("GET", "/v2/boards/b/members", {"limit": "50", "offset": "0"}, None)),
    (
        "members share b x@x.com y@x.com --role viewer --message Hi",
        ("POST", "/v2/boards/b/members", {}, {"emails": ["x@x.com", "y@x.com"], "role": "viewer", "message": "Hi"}),
    ),
    ("members update b 7 --role viewer", ("PATCH", "/v2/boards/b/members/7", {}, {"role": "viewer"})),
    ("members remove b 7 --yes", ("DELETE", "/v2/boards/b/members/7", {}, None)),
    (
        "items list b --type card --parent 9",
        ("GET", "/v2/boards/b/items", {"type": "card", "parent_item_id": "9", "limit": "50"}, None),
    ),
    ("items get b 5", ("GET", "/v2/boards/b/items/5", {}, None)),
    ('items create b cards --data {"d":1}', ("POST", "/v2/boards/b/cards", {}, {"d": 1})),
    ('items update b 5 --type cards --data {"d":1}', ("PATCH", "/v2/boards/b/cards/5", {}, {"d": 1})),
    ("items delete b 5 --yes", ("DELETE", "/v2/boards/b/items/5", {}, None)),
    ("tags list b", ("GET", "/v2/boards/b/tags", {"limit": "50", "offset": "0"}, None)),
    ("tags create b T --color red", ("POST", "/v2/boards/b/tags", {}, {"title": "T", "fillColor": "red"})),
    ("tags attach b 5 8", ("POST", "/v2/boards/b/items/5", {"tag_id": "8"}, None)),
    ("tags detach b 5 8", ("DELETE", "/v2/boards/b/items/5", {"tag_id": "8"}, None)),
    ("tags delete b 8 --yes", ("DELETE", "/v2/boards/b/tags/8", {}, None)),
    (
        "request GET /v2/boards/{board}/items --board b= --param type=frame --param q=a=b",
        ("GET", "/v2/boards/b%3D/items", {"type": "frame", "q": "a=b"}, None),
    ),
    ('request post /v2/x --data {"d":1}', ("POST", "/v2/x", {}, {"d": 1})),
]


@pytest.mark.parametrize(("command", "expected"), COMMANDS, ids=[c[0] for c in COMMANDS])
def test_command_sends_the_right_request(cli, miro, command, expected):
    cli(*command.split())
    assert len(miro.requests) == 1
    assert (miro.last.method, miro.last.path, miro.last.query, miro.last.body) == expected


def test_items_list_all_follows_pagination(cli, miro):
    miro.reply({"data": [1], "cursor": "c"})
    miro.reply({"data": [2]})
    assert cli("items", "list", "b", "--all") == [1, 2]


def test_data_can_come_from_a_file(cli, miro, tmp_path):
    body = tmp_path / "body.json"
    body.write_text('{"data": {"content": "Hi"}}')
    cli("items", "create", "b", "sticky_notes", "--data", f"@{body}")
    assert miro.last.body == {"data": {"content": "Hi"}}


DESTRUCTIVE = [
    "board delete b",
    "members remove b 7",
    "items delete b 5",
    "tags delete b 8",
    "request delete /v2/boards/b",
]


@pytest.mark.parametrize("command", DESTRUCTIVE)
def test_destructive_command_needs_yes(cli_error, miro, command):
    assert "without --yes" in cli_error(*command.split())
    assert miro.requests == []


@pytest.mark.parametrize("command", DESTRUCTIVE)
def test_destructive_command_can_be_previewed(cli, miro, command):
    preview = cli("--dry-run", *command.split())
    assert (preview["dry_run"], preview["method"]) == (True, "DELETE")
    assert miro.requests == []


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["request", "GET", "/v2/boards/{board}"], "pass --board"),
        (["request", "GET", "/v2/boards", "--param", "oops"], "expects key=value"),
        (["request", "GET", "https://evil.example/"], "Refusing to send the Miro token"),
        (["items", "create", "b", "cards", "--data", "{bad"], "Invalid JSON in argument"),
        (["board", "create", "--name", "N", "--policy", "{bad"], "Invalid JSON in argument"),
        (["items", "create", "b", "cards", "--data", "@missing.json"], "Cannot read missing.json"),
    ],
)
def test_bad_arguments_are_explained(cli_error, miro, argv, message):
    assert message in cli_error(*argv)
    assert miro.requests == []


# ---- the script as a real process ----


def run_script(*argv, **env):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *argv],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_success_prints_json_to_stdout(miro):
    miro.reply({"id": "b", "name": "Demo"})
    result = run_script("board", "get", "b", MIRO_TOKEN="t", MIRO_API_BASE=miro.url)
    assert (result.returncode, result.stderr) == (0, "")
    assert json.loads(result.stdout) == {"id": "b", "name": "Demo"}


def test_api_error_prints_json_to_stderr_and_exits_1(miro):
    miro.reply({"message": "Board not found"}, status=404)
    result = run_script("board", "get", "b", MIRO_TOKEN="s3cret", MIRO_API_BASE=miro.url)
    assert (result.returncode, result.stdout) == (1, "")
    assert json.loads(result.stderr) == {
        "error": True,
        "status": 404,
        "method": "GET",
        "url": f"{miro.url}/v2/boards/b",
        "body": {"message": "Board not found"},
    }
    assert "s3cret" not in result.stderr


def test_failed_create_warns_that_it_may_have_gone_through(miro):
    miro.reply({}, status=500)
    result = run_script("board", "create", "--name", "N", MIRO_TOKEN="t", MIRO_API_BASE=miro.url)
    assert result.returncode == 1
    assert "Check Miro" in json.loads(result.stderr)["hint"]


def test_missing_token_exits_1_with_instructions():
    result = run_script("whoami")
    assert (result.returncode, result.stdout) == (1, "")
    assert "No Miro token found" in json.loads(result.stderr)["message"]
