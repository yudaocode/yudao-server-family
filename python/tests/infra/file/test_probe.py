"""文件模块与 Java 的逐条对照，期望值来自 Go 参照在 JDK 17.0.17、hutool 5.8.48、Spring 6.2.19、Jackson 2.21.4、
tika-core 3.3.1 上的实跑（testdata 从 go/internal/infra/file/testdata 原样复制）：

- java_probe.jsonl：452 条工具函数用例（路径与文件名校验、URL 编解码、去掉查询串、退化文件名、存储配置的转换）；
- config_number_probe.tsv：39 条，存储配置的字符串字段收到 JSON 数字；
- upload_probe.tsv.gz：377 份语料（tests/infra/filetype/testdata/corpus.zip）各配 59 个文件名，上传的类型识别、
  校验与补扩展名，以及下载的 Content-Type、inline/attachment 与 CSP sandbox。
"""

from __future__ import annotations

import gzip
import json
import os
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.util.convert import NumberFormatError
from app.infra.enums import FILE_TYPE_NOT_ALLOWED
from app.infra.file import filetype
from app.infra.file.attachment import attachment_headers, content_disposition, fallback_filename
from app.infra.file.client import (
    StoredConfigError,
    class_of_storage,
    convert_config,
    convert_string,
    parse_stored_config,
)
from app.infra.file.path import ext_name, get_name, is_directory_valid, validate_file_name, validate_path
from app.infra.file.service import append_extension, validate_content_type
from app.infra.file.url import (
    IllegalEscapeError,
    _rebuild_path,
    decode_url_path,
    encode_url_path,
    encode_url_path_segment,
    remove_url_query,
)

TESTDATA = Path(__file__).parent / "testdata"
CORPUS = Path(__file__).parent.parent / "filetype" / "testdata" / "corpus.zip"
JAVA_PROBE_CASES = 452
_DECODER = json.JSONDecoder(parse_float=Decimal)


def _valid(check: object, value: str) -> str:
    try:
        result = check(value)  # type: ignore[operator]
    except ServiceException:
        return "INVALID"
    return "INVALID" if result is False else "OK"


def _config_json(config: object) -> str:
    return config.to_json()  # type: ignore[attr-defined,no-any-return]


def _probe(kind: str, value: str) -> str:
    if kind == "extName":
        return ext_name(value)
    if kind == "getName":
        return get_name(value)
    if kind == "validFileName":
        return _valid(validate_file_name, value)
    if kind == "validPath":
        return _valid(validate_path, value)
    if kind == "validDir":
        return _valid(is_directory_valid, value)
    if kind == "encodeSegment":
        return encode_url_path_segment(value)
    if kind == "encodePath":
        return encode_url_path(value)
    if kind == "decodePath":
        try:
            return decode_url_path(value)
        except IllegalEscapeError:
            return "ERR IllegalArgumentException"
    if kind == "removeQuery":
        got = remove_url_query(value)
        # 相对地址拼进程的工作目录：期望值里探针的工作目录换成了 {workdir}，前缀用同样编码后的工作目录比较
        prefix = "file:" + _rebuild_path(os.getcwd()) + "/"
        return "file:{workdir}/" + got[len(prefix) :] if got.startswith(prefix) else got
    if kind == "fallback":
        return fallback_filename(value)
    if kind == "subAfterGet":
        return value.partition("/get/")[2]
    try:
        if kind == "parseDb":
            # 探针直接调 FileClientConfigTypeHandler#parse，样本里没有空白文本
            # （空白由 AbstractJsonTypeHandler 先读成 null）
            stored = parse_stored_config(value)
            assert stored is not None
            return _config_json(stored)
        if kind.startswith("toBean:"):
            config_class = class_of_storage(int(kind.removeprefix("toBean:")))
            assert config_class is not None
            return _config_json(convert_config(config_class, _DECODER.decode(value)))
    except NumberFormatError:
        return "ERR NumberFormatException"
    except StoredConfigError:
        return "ERR IllegalArgumentException"
    raise AssertionError(f"未知的用例类型 {kind}")


def test_java_probe() -> None:
    lines = (TESTDATA / "java_probe.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == JAVA_PROBE_CASES
    mismatches = []
    for line in lines:
        kind, value, want = json.loads(line)
        got = _probe(kind, value)
        if got != want:
            mismatches.append((kind, value, got, want))
    assert mismatches == []


def test_config_number_to_string() -> None:
    lines = (TESTDATA / "config_number_probe.tsv").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 39
    mismatches = []
    for line in lines:
        value, want = line.split("\t")
        number: int | Decimal = Decimal(value) if any(ch in value for ch in ".eE") else int(value)
        got = convert_string(number)
        if got != want:
            mismatches.append((value, got, want))
    assert mismatches == []


def _upload_result(head: bytes, name: str, detected: str) -> str:
    try:
        validate_content_type(detected, name)
    except ServiceException as error:
        if error.code == FILE_TYPE_NOT_ALLOWED.code:
            return detected + " NOT_ALLOWED"
        return f"{detected} ERR {error.msg}"
    return f"{detected} OK {append_extension(name, detected)}"


def _attach_result(headers: dict[str, str]) -> str:
    assert headers["X-Content-Type-Options"] == "nosniff"
    result = headers["Content-Type"] + " " + headers["Content-Disposition"].partition(";")[0]
    if headers.get("Content-Security-Policy") == "sandbox":
        result += " sandbox"
    return result


def test_upload_and_attachment_match_java(monkeypatch: pytest.MonkeyPatch) -> None:
    # 每条用例按同一头部识别三次（上传一次，下载响应头按文件名、按内容各一次）：识别是纯函数，
    # 按（头部, 文件名）记住结果，比对内容不变，用时约为原来的三分之一
    detect = filetype.detect
    detected: dict[tuple[bytes, str | None], str] = {}

    def cached_detect(data: bytes, name: str | None) -> str:
        key = (data, name)
        if key not in detected:
            detected[key] = detect(data, name)
        return detected[key]

    monkeypatch.setattr(filetype, "detect", cached_detect)
    with zipfile.ZipFile(CORPUS) as archive:
        corpus = {
            entry.filename.rsplit("/", 1)[-1]: archive.read(entry) for entry in archive.infolist() if not entry.is_dir()
        }
    lines = gzip.decompress((TESTDATA / "upload_probe.tsv.gz").read_bytes()).decode("utf-8").splitlines()
    # 377 份语料各配 59 个文件名：读取中断或文件被截短时失败，而不是少比对几条
    assert len(lines) == 377 * 59
    mismatches = []
    for line in lines:
        fields = line.split("\t")
        assert len(fields) == 4, line
        corpus_name, name, want_upload, want_attach = fields
        head = corpus[corpus_name][: filetype.DETECT_LIMIT]
        got_upload = _upload_result(head, name, cached_detect(head, name))
        got_attach = _attach_result(attachment_headers(name, head))
        if (got_upload, got_attach) != (want_upload, want_attach):
            mismatches.append((corpus_name, name, got_upload, want_upload, got_attach, want_attach))
    assert mismatches[:20] == []


@pytest.mark.parametrize(
    ("filename", "want"),
    [
        ("a.png", "inline;filename=\"a.png\";filename*=UTF-8''a.png"),
        ("中文 a.png", "inline;filename=\"__ a.png\";filename*=UTF-8''%E4%B8%AD%E6%96%87%20a.png"),
        ('a"b\\c.png', 'inline;filename="a\\"b\\\\c.png";filename*=UTF-8\'\'a%22b%5Cc.png'),
        (chr(0x1F600) + ".png", "inline;filename=\"__.png\";filename*=UTF-8''%F0%9F%98%80.png"),
        ("", "inline;filename=\"download\";filename*=UTF-8''"),
    ],
)
def test_content_disposition(filename: str, want: str) -> None:
    assert content_disposition("inline", filename) == want
