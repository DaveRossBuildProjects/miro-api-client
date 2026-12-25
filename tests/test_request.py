"""The HTTP core: what is sent, what comes back, retries and pagination."""

import socket
import time
from email.utils import formatdate

import pytest

from miro_api import MAX_RETRIES, MiroClient, MiroError


def test_get_sends_auth_and_drops_unset_params(client, miro):
    miro.reply({"id": "1"})
    assert client.get("/v2/boards", query="a & b", team_id=None) == {"id": "1"}
    assert (miro.last.method, miro.last.path) == ("GET", "/v2/boards")
    assert miro.last.query == {"query": "a & b"}
    assert miro.last.headers["Authorization"] == "Bearer test-token"
    assert miro.last.headers["Content-Type"] is None
    assert miro.last.body is None


def test_body_is_sent_as_json(client, miro):
    client.request("post", "/v2/boards", body={"name": "Café"})
    assert miro.last.method == "POST"
    assert miro.last.headers["Content-Type"] == "application/json"
    assert miro.last.body == {"name": "Café"}


def test_params_extend_an_existing_query_string(client, miro):
    client.request("GET", "/v2/boards?limit=5", params={"query": "x"})
    assert miro.last.query == {"limit": "5", "query": "x"}


def test_full_url_on_the_same_host_is_used_as_given(client, miro):
    client.request("GET", f"{miro.url}/v2/boards")
    assert miro.last.path == "/v2/boards"


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example/v2/boards",
        "https://api.miro.com.evil.example/v2/boards",
        "https://api.miro.com@evil.example/v2/boards",
        "http://api.miro.com/v2/boards",  # right host, but unencrypted
        "@evil.example/v2/boards",
        ".evil.example/v2/boards",
    ],
)
def test_token_is_never_sent_to_another_host(monkeypatch, path, dry_run):
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: pytest.fail("request was sent"))
    client = MiroClient(token="t", base_url="https://api.miro.com", dry_run=dry_run)
    with pytest.raises(SystemExit, match="Refusing to send the Miro token"):
        client.request("GET", path)


def test_token_is_not_forwarded_on_redirect(client, miro):
    miro.reply({}, status=302, headers={"Location": f"{miro.url}/elsewhere"})
    client.get("/v2/boards")
    first, redirected = miro.requests
    assert first.headers["Authorization"] == "Bearer test-token"
    assert redirected.path == "/elsewhere"
    assert redirected.headers["Authorization"] is None


def test_empty_response_becomes_a_success_object(client, miro):
    miro.reply(None, status=204)
    assert client.request("DELETE", "/v2/boards/b") == {"status": 204, "ok": True}


def test_dry_run_describes_the_request_without_sending_it(miro):
    client = MiroClient(dry_run=True, base_url=miro.url + "/")
    assert client.request("patch", "/v2/boards/b", params={"a": 1}, body={"name": "n"}) == {
        "dry_run": True,
        "method": "PATCH",
        "url": f"{miro.url}/v2/boards/b?a=1",
        "body": {"name": "n"},
    }
    assert miro.requests == []


# ---- errors and retries ----


def test_client_error_raises_at_once_with_the_api_message(client, miro, sleeps):
    miro.reply({"message": "Board not found"}, status=404)
    with pytest.raises(MiroError) as exc:
        client.get("/v2/boards/nope")
    assert exc.value.status == 404
    assert exc.value.body == {"message": "Board not found"}
    assert exc.value.method == "GET"
    assert "HTTP 404" in str(exc.value)
    assert "test-token" not in str(exc.value)
    assert len(miro.requests) == 1
    assert sleeps == []


def test_non_json_error_body_is_kept_as_text(client, miro):
    miro.reply("<h1>Forbidden</h1>", status=403)
    with pytest.raises(MiroError) as exc:
        client.get("/v2/boards")
    assert exc.value.body == "<h1>Forbidden</h1>"


@pytest.mark.parametrize("status", [429, 500, 503])
def test_temporary_failure_is_retried(client, miro, sleeps, status):
    miro.reply({}, status=status)
    miro.reply({"id": "1"})
    assert client.get("/v2/boards") == {"id": "1"}
    assert sleeps == [1]


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_repeatable_writes_are_retried_after_a_server_error(client, miro, sleeps, method):
    miro.reply({}, status=503)
    client.request(method, "/v2/boards/b")
    assert len(miro.requests) == 2


@pytest.mark.parametrize(
    "create",
    [
        lambda c: c.create_board("N"),
        lambda c: c.copy_board("b"),
        lambda c: c.copy_board_v1("b"),
        lambda c: c.create_item("b", "cards", {}),
    ],
    ids=["create_board", "copy_board", "copy_board_v1", "create_item"],
)
def test_creates_are_not_repeated_after_a_server_error(client, miro, sleeps, create):
    """Miro may have done the work before failing, so a retry could make a duplicate."""
    miro.reply({}, status=503)
    with pytest.raises(MiroError, match="HTTP 503.*may have gone through"):
        create(client)
    assert len(miro.requests) == 1


def test_creates_are_retried_when_rate_limited(client, miro, sleeps):
    miro.reply({}, status=429)
    miro.reply({"id": "new"})
    assert client.create_board("N") == {"id": "new"}


def test_retry_after_can_be_a_date(client, miro, sleeps):
    miro.reply({}, status=429, headers={"Retry-After": formatdate(time.time() + 30, usegmt=True)})
    miro.reply({}, status=429, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})
    client.get("/v2/boards")
    assert 25 < sleeps[0] <= 30
    assert sleeps[1] == 0  # already past


@pytest.mark.parametrize("value", ["soon", "nan", "-5"])
def test_unreadable_retry_after_falls_back_to_backoff(client, miro, sleeps, value):
    miro.reply({}, status=429, headers={"Retry-After": value})
    client.get("/v2/boards")
    assert sleeps == [1]


def test_retry_after_is_honoured_and_capped_at_a_minute(client, miro, sleeps):
    miro.reply({}, status=429, headers={"Retry-After": "7"})
    miro.reply({}, status=429, headers={"Retry-After": "3600"})
    client.get("/v2/boards")
    assert sleeps == [7, 60]


def test_gives_up_after_max_retries_with_exponential_backoff(client, miro, sleeps):
    for _ in range(MAX_RETRIES):
        miro.reply({"message": "slow down"}, status=429)
    with pytest.raises(MiroError) as exc:
        client.get("/v2/boards")
    assert exc.value.status == 429
    assert exc.value.body == {"message": "slow down"}
    assert len(miro.requests) == MAX_RETRIES
    assert sleeps == [1, 2, 4, 8]


def test_unreachable_host_is_reported_as_a_network_error():
    with socket.socket() as sock:  # bound but not listening, so connections are refused
        sock.bind(("127.0.0.1", 0))
        client = MiroClient(token="t", base_url=f"http://127.0.0.1:{sock.getsockname()[1]}")
        with pytest.raises(MiroError, match="Network error") as exc:
            client.get("/v2/boards")
    assert exc.value.status == 0


def test_timeout_while_reading_is_reported_as_a_network_error(client, monkeypatch):
    def time_out(*args, **kwargs):
        raise socket.timeout("timed out")

    monkeypatch.setattr("urllib.request.urlopen", time_out)
    with pytest.raises(MiroError, match="Network error: timed out"):
        client.get("/v2/boards")


# ---- pagination ----


def test_cursor_pagination_follows_cursors_and_keeps_filters(client, miro):
    miro.reply({"data": [1, 2], "cursor": "next"})
    miro.reply({"data": [3]})
    assert client.list_items("b", item_type="frame") == [1, 2, 3]
    assert [r.query for r in miro.requests] == [
        {"limit": "50", "type": "frame"},
        {"limit": "50", "type": "frame", "cursor": "next"},
    ]


def test_offset_pagination_advances_until_total(client, miro):
    miro.reply({"data": [1, 2], "total": 3})
    miro.reply({"data": [3], "total": 3})
    assert client.list_members("b") == [1, 2, 3]
    assert [r.query["offset"] for r in miro.requests] == ["0", "2"]


def test_offset_pagination_stops_on_an_empty_page(client, miro):
    miro.reply({"data": [1], "total": 99})
    miro.reply({"data": [], "total": 99})
    assert client.list_tags("b") == [1]


@pytest.mark.parametrize("method", ["list_items", "list_members"])
def test_dry_run_shows_only_the_first_page(method):
    assert getattr(MiroClient(dry_run=True), method)("b")["dry_run"] is True
