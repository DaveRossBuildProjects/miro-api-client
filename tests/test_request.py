"""The HTTP core: what is sent, what comes back, retries and pagination."""

import socket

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


def test_full_url_is_used_as_given(miro):
    client = MiroClient(token="t", base_url="http://unused.invalid")
    client.request("GET", f"{miro.url}/v2/boards")
    assert miro.last.path == "/v2/boards"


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
