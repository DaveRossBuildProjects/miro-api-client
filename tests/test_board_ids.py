"""Boards can be named by raw ID or by any URL copied from the browser."""

import pytest

from miro_api import board_id_from, enc


@pytest.mark.parametrize(
    "ref",
    [
        "uXjVAbCdEfG=",
        "  uXjVAbCdEfG=\n",
        "uXjVAbCdEfG%3D",
        "https://miro.com/app/board/uXjVAbCdEfG=/",
        "https://miro.com/app/board/uXjVAbCdEfG=",
        "https://miro.com/app/board/uXjVAbCdEfG%3D/",
        "https://miro.com/app/board/uXjVAbCdEfG=/?moveToWidget=345&cot=14",
        "https://miro.com/app/board/uXjVAbCdEfG=#comment",
    ],
)
def test_every_form_resolves_to_the_same_id(ref):
    assert board_id_from(ref) == "uXjVAbCdEfG="
    assert enc(ref) == "uXjVAbCdEfG%3D"


def test_encoded_id_cannot_add_path_segments():
    assert enc("a/b?c") == "a%2Fb%3Fc"
