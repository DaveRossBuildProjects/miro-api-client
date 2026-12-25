"""Each client method maps to the documented Miro method, path, query and body."""

import pytest

BOARD = "https://miro.com/app/board/uXjV=/"
PATH = "/v2/boards/uXjV%3D"

# (method name, args, kwargs) -> (HTTP method, path, query, JSON body)
CASES = [
    (
        ("list_boards", [], {"query": "q", "team_id": "t"}),
        ("GET", "/v2/boards", {"query": "q", "team_id": "t", "limit": "20"}, None),
    ),
    (("get_board", [BOARD], {}), ("GET", PATH, {}, None)),
    (("create_board", ["N"], {}), ("POST", "/v2/boards", {}, {"name": "N"})),
    (
        ("create_board", ["N"], {"description": "", "team_id": "t", "policy": {"p": 1}}),
        ("POST", "/v2/boards", {}, {"name": "N", "description": "", "teamId": "t", "policy": {"p": 1}}),
    ),
    (
        (
            "update_board",
            [BOARD],
            {"name": "N", "description": "", "policy": {"p": 1}, "team_id": "t", "project_id": "s"},
        ),
        ("PATCH", PATH, {}, {"name": "N", "description": "", "policy": {"p": 1}, "teamId": "t", "projectId": "s"}),
    ),
    # copy_from is a query parameter, so the ID must be encoded once and not twice.
    (("copy_board", [BOARD], {"name": "C"}), ("PUT", "/v2/boards", {"copy_from": "uXjV="}, {"name": "C"})),
    (("copy_board", [BOARD], {}), ("PUT", "/v2/boards", {"copy_from": "uXjV="}, {})),
    (("copy_board_v1", [BOARD], {}), ("POST", "/v1/boards/uXjV%3D/copy", {}, None)),
    (("delete_board", [BOARD], {}), ("DELETE", PATH, {}, None)),
    (
        ("share_board", [BOARD, ("a@x.com", "b@x.com")], {}),
        ("POST", PATH + "/members", {}, {"emails": ["a@x.com", "b@x.com"], "role": "editor"}),
    ),
    (
        ("share_board", [BOARD, ["a@x.com"], "viewer", "Hi"], {}),
        ("POST", PATH + "/members", {}, {"emails": ["a@x.com"], "role": "viewer", "message": "Hi"}),
    ),
    (("update_member", [BOARD, "7", "viewer"], {}), ("PATCH", PATH + "/members/7", {}, {"role": "viewer"})),
    (("remove_member", [BOARD, "7"], {}), ("DELETE", PATH + "/members/7", {}, None)),
    (
        ("list_items", [BOARD, "card", "9"], {"all_pages": False}),
        ("GET", PATH + "/items", {"type": "card", "parent_item_id": "9", "limit": "50"}, None),
    ),
    (("get_item", [BOARD, "5"], {}), ("GET", PATH + "/items/5", {}, None)),
    (("create_item", [BOARD, "cards", {"data": {}}], {}), ("POST", PATH + "/cards", {}, {"data": {}})),
    (
        ("update_item", [BOARD, "5"], {"body": {"parent": {"id": "9"}}}),
        ("PATCH", PATH + "/items/5", {}, {"parent": {"id": "9"}}),
    ),
    (("update_item", [BOARD, "5", "cards", {"style": {}}], {}), ("PATCH", PATH + "/cards/5", {}, {"style": {}})),
    (("delete_item", [BOARD, "5"], {}), ("DELETE", PATH + "/items/5", {}, None)),
    (("create_tag", [BOARD, "T"], {}), ("POST", PATH + "/tags", {}, {"title": "T"})),
    (("create_tag", [BOARD, "T", "red"], {}), ("POST", PATH + "/tags", {}, {"title": "T", "fillColor": "red"})),
    (("attach_tag", [BOARD, "5", "8"], {}), ("POST", PATH + "/items/5", {"tag_id": "8"}, None)),
    (("detach_tag", [BOARD, "5", "8"], {}), ("DELETE", PATH + "/items/5", {"tag_id": "8"}, None)),
    (("delete_tag", [BOARD, "8"], {}), ("DELETE", PATH + "/tags/8", {}, None)),
]


@pytest.mark.parametrize(("call", "expected"), CASES, ids=[f"{i}-{case[0][0]}" for i, case in enumerate(CASES)])
def test_request_shape(client, miro, call, expected):
    name, args, kwargs = call
    getattr(client, name)(*args, **kwargs)
    assert len(miro.requests) == 1
    assert (miro.last.method, miro.last.path, miro.last.query, miro.last.body) == expected


def test_list_boards_can_fetch_every_page(client, miro):
    miro.reply({"data": [1], "total": 2})
    miro.reply({"data": [2], "total": 2})
    assert client.list_boards(all_pages=True) == [1, 2]


def test_update_board_refuses_an_empty_update(client, miro):
    with pytest.raises(SystemExit, match="Nothing to update"):
        client.update_board(BOARD)
    assert miro.requests == []


def test_copy_v1_renames_the_new_board_not_the_template(client, miro):
    miro.reply({"id": "new=", "name": "Copy of Template"})
    miro.reply({"id": "new=", "name": "Acme"})
    assert client.copy_board_v1(BOARD, name="Acme") == {"id": "new=", "name": "Acme"}
    copy, rename = miro.requests
    assert (copy.method, copy.path) == ("POST", "/v1/boards/uXjV%3D/copy")
    assert (rename.method, rename.path, rename.body) == ("PATCH", "/v2/boards/new%3D", {"name": "Acme"})
