"""异常安全投影（app.framework.common.exception.safe_exception）的单测：应用日志与 API 错误日志共用同一投影。

所有敏感值都是合成占位值（PLACEHOLDER-*），断言投影结果里不出现。
"""

from __future__ import annotations

import json
import logging
import sys
import time
from unittest import mock

import pytest

from app.framework.apilog.exception import exception_columns
from app.framework.common.exception import safe_exception
from app.framework.common.exception.safe_exception import (
    MAX_CHAIN,
    RAW_MAX_LENGTH,
    SUMMARY_MAX_LENGTH,
    cause_chain,
    safe_message,
    safe_summary,
)
from app.framework.config import JsonFormatter

SECRETS = (
    "PLACEHOLDER-PW",
    "PLACEHOLDER-TOKEN",
    "PLACEHOLDER-BEARER",
    "PLACEHOLDER-URLPW",
    "PLACEHOLDER-ROW",
    "placeholder.user@example.invalid",
    "PLACEHOLDER-INNER",
)


class Unprintable(Exception):
    def __str__(self) -> str:
        raise ValueError("PLACEHOLDER-PW")


def raise_with_secret_cause() -> None:
    try:
        raise ValueError("connect mysql://root:PLACEHOLDER-URLPW@db:3306/x password=PLACEHOLDER-INNER")
    except ValueError as error:
        raise RuntimeError("Duplicate entry 'PLACEHOLDER-ROW' for key 'uk_name'") from error


def test_summary_masks_synthetic_secrets() -> None:
    text = (
        "login failed password=PLACEHOLDER-PW, refreshToken: PLACEHOLDER-TOKEN "
        "Authorization Bearer PLACEHOLDER-BEARER url=redis://u:PLACEHOLDER-URLPW@h:6379/0 "
        "mail placeholder.user@example.invalid value 'PLACEHOLDER-ROW'\n\tnext\u2028line"
    )
    summary = safe_summary(RuntimeError(text))
    for secret in SECRETS:
        assert secret not in summary
    assert "\n" not in summary and "\t" not in summary and "\u2028" not in summary
    assert summary.startswith("login failed password=***")
    assert "redis://***@h:6379/0" in summary and "'***'" in summary and "Bearer ***" in summary


def test_nested_and_quoted_sensitive_keys_are_masked() -> None:
    assert safe_summary(RuntimeError("a=token=PLACEHOLDER-TOKEN b")) == "a=token=*** b"
    text = '{"accessToken": "PLACEHOLDER-TOKEN", "name": "n"}'
    assert safe_summary(RuntimeError(text)) == '{"accessToken": ***, "name": "n"}'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Authorization: Token PLACEHOLDER-TOKEN", "Authorization: ***"),
        ('Authorization: Digest username="u", response="PLACEHOLDER-PW"', "Authorization: ***"),
        ("Cookie: a=PLACEHOLDER-TOKEN; JSESSIONID=PLACEHOLDER-PW", "Cookie: ***"),
        ("Set-Cookie: sid=PLACEHOLDER-TOKEN", "Set-Cookie: ***"),
        ("pass=PLACEHOLDER-PW passphrase=PLACEHOLDER-PW", "pass=*** passphrase=***"),
        ("sessionId=PLACEHOLDER-TOKEN", "sessionId=***"),
        ('password="PLACEHOLDER\\"PLACEHOLDER-PW" next', "password=*** next"),
        ("redis://u:PLACEHOLDER@PLACEHOLDER-URLPW@h:6379/0", "redis://***@h:6379/0"),
        ("Digest PLACEHOLDER-PW", "Digest ***"),
        ("jwt eyJhbGciOiJIUzI1NiJ9.eyJQTEFDRUhPTERFUiJ9.PLACEHOLDER-SIG end", "jwt *** end"),
        ("mobile 13800000000 id 213800000000", "mobile *** id 213800000000"),
        ("Unknown column 'PLACEHOLDER-COL' in 'PLACEHOLDER-ROW'", "Unknown column 'PLACEHOLDER-COL' in '***'"),
        ("Table 'db.t' doesn't exist", "Table 'db.t' doesn't exist"),
    ],
)
def test_summary_masks_header_and_value_forms(text: str, expected: str) -> None:
    assert safe_summary(RuntimeError(text)) == expected


def test_summary_only_reads_the_head_of_long_text() -> None:
    # 只投影前 RAW_MAX_LENGTH 个字符，后面的内容不进入结果
    text = "x" * RAW_MAX_LENGTH + " password=PLACEHOLDER-PW"
    assert safe_summary(RuntimeError(text)) == "x" * SUMMARY_MAX_LENGTH + "…"


def test_summary_is_linear_on_long_runs() -> None:
    # 正则不在长串里逐位回溯：绕过开头截断，直接对 20 万字符的文本跑各步骤。量本进程的 CPU 时间（机器负载高时墙钟
    # 不可靠），线性时每条约几十毫秒，平方级退化要数分钟，阈值只拦住后者
    texts = ("a" * 200_000, "a" * 200_000 + "=", "x:" * 100_000, "a." * 100_000, "a-" * 100_000, "a_" * 100_000)
    started = time.process_time()
    for text in texts:
        with mock.patch.object(safe_exception, "RAW_MAX_LENGTH", len(text)):
            safe_summary(RuntimeError(text))
    assert time.process_time() - started < 3.0


def test_summary_unprintable_and_length() -> None:
    assert safe_message(Unprintable()) == "Unprintable: <unprintable>"
    summary = safe_summary(RuntimeError("x" * 1000))
    assert summary == "x" * SUMMARY_MAX_LENGTH + "…"


def test_cause_chain_is_bounded_and_cycle_safe() -> None:
    first = RuntimeError("a")
    second = RuntimeError("b")
    first.__cause__ = second
    second.__cause__ = first
    assert cause_chain(first) == [first, second]
    head = current = RuntimeError("0")
    for index in range(1, 40):
        nxt = RuntimeError(str(index))
        current.__cause__ = nxt
        current = nxt
    assert len(cause_chain(head)) == MAX_CHAIN


def test_exception_columns_nested_cause_masked() -> None:
    try:
        raise_with_secret_cause()
    except RuntimeError as error:
        columns = exception_columns(error)
    stored = "\n".join((columns.message, columns.root_cause_message, columns.stack_trace))
    for secret in SECRETS:
        assert secret not in stored
    assert columns.message == "RuntimeError: Duplicate entry '***' for key 'uk_name'"
    assert columns.root_cause_message == "ValueError: connect mysql://***@db:3306/x password=***"
    assert "\nCaused by: builtins.ValueError: connect mysql://***@db:3306/x password=***\n\tat " in columns.stack_trace
    # 栈只有位置，不带源码行
    assert "raise RuntimeError" not in columns.stack_trace


def test_json_formatter_uses_safe_projection() -> None:
    try:
        raise_with_secret_cause()
    except RuntimeError:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "系统异常", None, sys.exc_info())
    line = JsonFormatter().format(record)
    for secret in SECRETS:
        assert secret not in line
    payload = json.loads(line)
    assert payload["error"].startswith("builtins.RuntimeError: Duplicate entry '***' for key 'uk_name'\n\tat ")
    assert "Caused by: builtins.ValueError: " in payload["error"]


def test_json_formatter_survives_unprintable_exception() -> None:
    try:
        raise Unprintable()
    except Unprintable:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "系统异常", None, sys.exc_info())
    payload = json.loads(JsonFormatter().format(record))
    assert payload["error"].startswith("tests.framework.test_safe_exception.Unprintable: <unprintable>\n\tat ")
    assert "PLACEHOLDER-PW" not in payload["error"]
