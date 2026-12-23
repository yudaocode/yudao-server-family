"""存储配置的校验文案、`@class` JSON、上传路径与错误信息不带原值
（规则同 Go 参照 clientconfig_test.go、url_test.go）。"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.util.convert import NumberFormatError
from app.infra.file.client import (
    StoredConfigError,
    UnknownStorageError,
    convert_int,
    convert_string,
    parse_client_config,
    parse_stored_config,
)
from app.infra.file.service import generate_upload_path
from app.infra.file.url import FileUrlParseError, remove_url_query

_DECODER = json.JSONDecoder(parse_float=Decimal)


@pytest.mark.parametrize(
    ("storage", "config", "want"),
    [
        (1, "{}", "domain 不能为空"),
        (1, '{"domain":""}', "domain 不能为空"),
        (1, '{"domain":"127.0.0.1:48080"}', "domain 必须是 URL 格式"),
        (1, '{"domain":"http://127.0.0.1:48080"}', None),
        (10, '{"domain":"http://a"}', "基础路径不能为空"),
        (10, '{"basePath":"/tmp","domain":"http://a"}', None),
        (
            11,
            '{"basePath":"/","domain":"http://a","host":"h","username":"u","password":"p","mode":"Passive"}',
            "port 不能为空",
        ),
        (
            11,
            '{"basePath":"/","domain":"http://a","host":"h","port":21,"username":"u","password":"p"}',
            "连接模式不能为空",
        ),
        (12, '{"basePath":"/","domain":"http://a","host":"h","port":22,"username":"u"}', "密码不能为空"),
        (12, '{"basePath":"/","domain":"http://a","host":"","port":22,"username":"u","password":"p"}', "host 不能为空"),
        (
            20,
            '{"bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}',
            "endpoint 不能为空",
        ),
        (
            20,
            '{"endpoint":"","bucket":"","accessKey":"","accessSecret":"","enablePathStyleAccess":false,'
            '"enablePublicAccess":true}',
            None,
        ),
        (
            20,
            '{"endpoint":"e","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false}',
            "是否公开访问不能为空",
        ),
        (
            20,
            '{"endpoint":"s3.qiniucs.com","bucket":"b","accessKey":"k","accessSecret":"s",'
            '"enablePathStyleAccess":false,"enablePublicAccess":true}',
            "domain 不能为空",
        ),
        (
            20,
            '{"endpoint":"e","domain":"x","bucket":"b","accessKey":"k","accessSecret":"s",'
            '"enablePathStyleAccess":false,"enablePublicAccess":true}',
            "domain 必须是 URL 格式",
        ),
    ],
)
def test_parse_client_config_violations(storage: int, config: str, want: str | None) -> None:
    raw = _DECODER.decode(config)
    if want is None:
        assert parse_client_config(storage, raw).storage == storage
        return
    with pytest.raises(ServiceException) as raised:
        parse_client_config(storage, raw)
    assert (raised.value.code, raised.value.msg) == (400, "请求参数不正确:" + want)


def test_blank_stored_config_reads_as_null() -> None:
    """AbstractJsonTypeHandler：NULL 与 Character#isWhitespace 意义上的空白读成 null；不换行空格照常解析（失败）。"""
    for text in (None, "", " ", "\t\n", "\u3000\u2003"):
        assert parse_stored_config(text) is None
    with pytest.raises(StoredConfigError):
        parse_stored_config("\u00a0")


def test_unknown_storage_is_system_error() -> None:
    with pytest.raises(UnknownStorageError):
        parse_client_config(2, {})


def test_client_config_json_and_wire() -> None:
    config = parse_client_config(10, _DECODER.decode('{"domain":"http://a<b>","basePath":"/t","@class":"x","extra":1}'))
    name = "cn.iocoder.yudao.module.infra.framework.file.core.client.local.LocalFileClientConfig"
    assert config.to_json() == '{"@class":"' + name + '","basePath":"/t","domain":"http://a<b>"}'
    assert list(config.to_wire().items()) == [("@class", name), ("basePath", "/t"), ("domain", "http://a<b>")]
    # 控制字符按 Jackson 转义（短转义与大写十六进制）
    db = parse_client_config(1, {"domain": "http://a/" + chr(1) + "\n"})
    assert db.to_json().endswith('"domain":"http://a/\\u0001\\n"}')


@pytest.mark.parametrize(
    ("name", "directory", "want"),
    [
        ("a.png", None, "20261207/a.png"),
        ("a.png", "", "20261207/a.png"),
        ("a.png", "avatar", "avatar/20261207/a.png"),
        ("a.png", "editor-default-image/x", "editor-default-image/x/20261207/a.png"),
        ("", None, None),
        ("a/b.png", None, None),
        ("a.png", "/abs", None),
        ("a.png", "a/../b", None),
        ("a.png", "a/", None),
        ("..", None, None),
    ],
)
def test_generate_upload_path(name: str, directory: str | None, want: str | None) -> None:
    now = datetime(2026, 12, 7, 0, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    if want is None:
        with pytest.raises(ServiceException):
            generate_upload_path(name, directory, now)
        return
    assert generate_upload_path(name, directory, now) == want


@pytest.mark.parametrize(
    "raw",
    [
        "https://user:pass@example.invalid/a.png?sig=secret-sig" + chr(0x7F),
        "https://example.invalid:bad-port/a.png?sig=secret-sig",
        "https://[::1/a.png?sig=secret-sig",
        "https://exa mple.invalid/a.png?sig=secret-sig",
        "https://example.invalid/a%zz.png?sig=secret-sig",
    ],
)
def test_parse_errors_hide_input(raw: str) -> None:
    """URL 与配置数字无法解析时只给出固定分类：系统异常的消息会写进应用日志与 API 错误日志，不能带出原 URL 的查询串、
    用户信息或配置里的原值。"""
    with pytest.raises(FileUrlParseError) as raised:
        remove_url_query(raw)
    assert "secret" not in str(raised.value) and "pass" not in str(raised.value)


def test_number_errors_hide_input() -> None:
    with pytest.raises(NumberFormatError) as raised:
        convert_int("secret-1x")
    assert "secret" not in str(raised.value)
    with pytest.raises(NumberFormatError):
        convert_int(Decimal("1e999"))
    # 溢出的小数照 Java 写成 Infinity
    assert convert_string(Decimal("1e999")) == "Infinity"
    assert convert_string(Decimal("-1e999")) == "-Infinity"
