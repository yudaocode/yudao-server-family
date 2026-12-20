"""Hutool 空白判定与 JSON 外形判定：样本与结果同 Go 参照 `framework/hutool/hutool_test.go`（Hutool 5.8.48 实跑）。"""

from __future__ import annotations

import pytest

from app.framework.common.util.text import is_blank, is_type_json


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("", True),
        (" ", True),
        ("\t\r\n", True),
        ("\u00a0", True),
        ("\u3000", True),
        ("\ufeff", True),
        ("\u200b", False),
        ("\u200c", True),
        ("\u0085", False),
        ("\u001c", True),
        ("\u2028", True),
        ("\u3164", True),
        ("\u2800", True),
        ("\u180e", True),
        ("\u202a", True),
        ("\u0000", True),
        (" a ", False),
        ("\u00a0x", False),
        ("\u2007", True),
        ("\u202f", True),
    ],
)
def test_is_blank_matches_hutool(text: str, want: bool) -> None:
    assert is_blank(text) is want


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("", False),
        (" ", False),
        ("{}", True),
        ("[]", True),
        (" {} ", True),
        ("{", False),
        ("{x}", True),
        ("[1", False),
        ("\u3000{}", True),
        ("\t[a]\n", True),
        ("{]", False),
        ("null", False),
        ('"{}"', False),
        ("\u200b{}", False),
        ("{}\u200b", False),
        ("\ufeff{}", True),
        ("\u00a0{}", True),
        ("\u001c{}", True),
        ("\u0000{}", True),
        ("{}\u0085", False),
        ("[}", False),
        ("x{}", False),
        ("\u200c{}", True),
        ("{}\u180e", True),
        ("\u3164[]", True),
        ("\u2800[]", True),
        ("\u202a{}", True),
        ("\u2028{}", True),
        ("\u3000[] \u2029", True),
    ],
)
def test_is_type_json_matches_hutool(text: str, want: bool) -> None:
    assert is_type_json(text) is want
