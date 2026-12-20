"""`app.infra.file.filetype` 与 Java `FileTypeUtils`（JDK 17 + tika-core 3.3.1 + hutool）的对照测试。

用例表由 Go 参照在 Java 探针上实跑生成（原样复制自 `go/internal/infra/file/filetype/testdata`）：

- `corpus.zip`：合成的最小文件头语料（不含任何受版权保护的文件）；
- `detect_cases.tsv`：语料 id、文件名（转义写法，`\\N` 表示 null）、期望类型，对应
  `FileTypeUtils#getMineType(byte[], String)`；
- `name_cases.tsv`：仅文件名，对应 `getMineType(String)`；
- `ext_cases.tsv`：类型串、期望扩展名（`\\N` 为 Java 返回 null）、isImage、isScriptable；
- `xml_root_cases.tsv`：`XmlRootExtractor` 对小片段的根元素结果；
- `magic_samples.tsv.gz`：为 849 条 magic 中的 847 条（正则 x-ms-owner、x-dbf 由语料覆盖）各合成的命中样本及变体；
- `model.sha256`：Java 探针 `DumpModel` 转储的 SHA-256，用来比对内部模型（magic 排序、root-XML、文件名模式、类型表）。

Go 参照的差分模糊测试（`fuzz_test.go`，设置环境变量 `TIKA_FUZZ_DIR` 后运行）在这里同样按环境变量启用，默认跳过。
"""

from __future__ import annotations

import gzip
import hashlib
import importlib
import os
import re
import threading
import time
import zipfile
from pathlib import Path

import pytest

from app.infra.file import filetype
from app.infra.file.filetype import mime_types as mime_types_module
from app.infra.file.filetype.mime_types import MimeTypes, get_default_mime_types, load_mime_types
from app.infra.file.filetype.regex_utils import UnsupportedRegexError, compile_lookingat
from app.infra.file.filetype.string_utils import from_utf16_units, java_sort_key, utf16_units
from app.infra.file.filetype.xml_root import extract_root_element

TESTDATA = Path(__file__).parent / "testdata"
PACKAGE_DIR = Path(filetype.__file__).parent

# 与 Java 不一致的已知用例（键为「id TAB 转义后的文件名」），值是原因。测试要求这些用例仍然不一致：
# 一旦修复，条目必须删除。
KNOWN_DIFFERENCES: dict[str, str] = {}

# 各用例表的行数（表是固定的，行数变化说明表被改动）
DETECT_CASES = 2210
NAME_CASES = 444
EXT_CASES = 112
XML_ROOT_CASES = 100
MAGIC_SAMPLES = 4235
TIKA_MIMETYPES_SHA256 = "b213c35123f215e11a9fa12d7907c9bb0a5b79214a89eeaf343984ba69143e6d"


def unescape_tsv(text: str) -> str | None:
    """还原探针的转义：`\\N` 为 null，`\\\\` 为反斜杠，`\\uXXXX` 为 UTF-16 码元（代理对按码元成对出现，
    孤立的保持孤立）。"""
    if text == "\\N":
        return None
    units: list[int] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c != "\\":
            units.extend(utf16_units(c))
            i += 1
        elif text[i + 1] == "\\":
            units.append(0x5C)
            i += 2
        elif text[i + 1] == "u":
            units.append(int(text[i + 2 : i + 6], 16))
            i += 6
        else:
            raise AssertionError(f"非法转义: {text!r}")
    return from_utf16_units(units)


def read_tsv(name: str) -> list[list[str]]:
    raw = (TESTDATA / name).read_text(encoding="utf-8")
    return [line.split("\t") for line in raw.removesuffix("\n").split("\n")]


def load_corpus() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(TESTDATA / "corpus.zip") as zf:
        for info in zf.infolist():
            files[info.filename.removesuffix(".bin")] = zf.read(info)
    return files


def test_tika_mimetypes_xml_is_verbatim() -> None:
    """内嵌的 tika-mimetypes.xml 与 Go 参照（tika-core 3.3.1 jar 里的原文）逐字节一致。"""
    assert hashlib.sha256((PACKAGE_DIR / "tika-mimetypes.xml").read_bytes()).hexdigest() == TIKA_MIMETYPES_SHA256


def test_detect_matches_tika() -> None:
    """逐条比对 `detect` 与 Java 的 `tika.detect(data[, name])`。"""
    corpus = load_corpus()
    rows = read_tsv("detect_cases.tsv")
    consistent = known = 0
    failures: list[str] = []
    for case_id, raw_name, want in rows:
        assert case_id in corpus, f"语料缺少 {case_id}"
        name = unescape_tsv(raw_name)
        got = filetype.detect(corpus[case_id], name)
        key = f"{case_id}\t{raw_name}"
        if key in KNOWN_DIFFERENCES:
            assert got != want, (
                f"已知差异 {key!r} 现在一致了，请从 KNOWN_DIFFERENCES 删除（原因：{KNOWN_DIFFERENCES[key]}）"
            )
            known += 1
        elif got != want:
            failures.append(f"detect({case_id}, {raw_name!r}) = {got!r}，Java 为 {want!r}")
        else:
            consistent += 1
    print(f"detect 用例 {len(rows)} 条：一致 {consistent}，已知差异 {known}，不一致 {len(failures)}")
    assert not failures, "\n".join(failures[:40])
    assert len(rows) == DETECT_CASES
    assert consistent + known == DETECT_CASES


def test_magic_samples_match_tika() -> None:
    """为 Tika 的每一条 magic 合成命中样本及其变体（截断、前缀、后接 HTML），逐条比对识别结果，
    覆盖全部 magic 的写法以及优先级、长度排序。"""
    with gzip.open(TESTDATA / "magic_samples.tsv.gz", "rt", encoding="utf-8") as f:
        lines = f.read().removesuffix("\n").split("\n")
    failures: list[str] = []
    for line in lines:
        row = line.split("\t")
        data = bytes.fromhex(row[0])
        got = filetype.detect(data, None)
        if got != row[2]:
            failures.append(f"detect({data.hex()}) = {got!r}，Java 为 {row[2]!r}")
    print(f"magic 样本 {len(lines)} 条，不一致 {len(failures)}")
    assert not failures, "\n".join(failures[:30])
    assert len(lines) == MAGIC_SAMPLES


def test_detect_by_name_matches_tika() -> None:
    """对应 `FileTypeUtils#getMineType(String)`。"""
    rows = read_tsv("name_cases.tsv")
    failures: list[str] = []
    for row in rows:
        name = unescape_tsv(row[0])
        got = filetype.detect_by_name(name if name is not None else "")
        if got != row[1]:
            failures.append(f"detect_by_name({row[0]!r}) = {got!r}，Java 为 {row[1]!r}")
    print(f"detect_by_name 用例 {len(rows)} 条，不一致 {len(failures)}")
    assert not failures, "\n".join(failures[:40])
    assert len(rows) == NAME_CASES


def test_extension_matches_tika() -> None:
    """对应 `FileTypeUtils#getExtension`、`isImage`、`isScriptable`：`\\N` 的期望是 Java 返回 null，对应 None。"""
    rows = read_tsv("ext_cases.tsv")
    failures: list[str] = []
    for row in rows:
        mime = unescape_tsv(row[0])
        want_ext = unescape_tsv(row[1])
        got_ext = filetype.extension(mime)
        got_image, got_scriptable = filetype.is_image(mime), filetype.is_scriptable(mime)
        if got_ext != want_ext or (row[2] == "true") != got_image or (row[3] == "true") != got_scriptable:
            failures.append(
                f"{row[0]!r}: extension={got_ext!r} is_image={got_image} is_scriptable={got_scriptable}，"
                f"Java 为 {want_ext!r} {row[2]} {row[3]}"
            )
    print(f"extension 用例 {len(rows)} 条，不一致 {len(failures)}")
    assert not failures, "\n".join(failures)
    assert len(rows) == EXT_CASES


def test_extension_distinguishes_null_from_empty() -> None:
    """已登记但没有扩展名的类型返回空串，格式非法返回 None（Java 记录警告并返回 null）。"""
    assert filetype.extension("audio/webm") == ""
    assert filetype.extension("foo/bar") == ""
    assert filetype.extension("text/plain; charset=utf-8") == ""
    assert filetype.extension("foo") is None
    assert filetype.extension("") is None
    assert filetype.extension("text/pl ain") is None
    assert filetype.extension("image/png") == ".png"
    assert filetype.extension("IMAGE/PNG") == ".png"


def test_xml_root_matches_xerces() -> None:
    """对应 `XmlRootExtractor`：小片段在 JDK 内置 Xerces 下的根元素，`{命名空间}本地名` 或 NULL。"""
    escapes = {"\\n": "\n", "\\t": "\t", "\\u0001": "\x01", "\\ufeff": "\ufeff"}
    rows = read_tsv("xml_root_cases.tsv")
    failures: list[str] = []
    for want, escaped in rows:
        src = re.sub(r"\\n|\\t|\\u0001|\\ufeff", lambda m: escapes[m.group(0)], escaped)
        root = extract_root_element(src.encode("utf-8"))
        got = "NULL" if root is None else f"{{{root.ns}}}{root.local}"
        if got != want:
            failures.append(f"extract_root_element({escaped!r}) = {got}，Xerces 为 {want}")
    print(f"XML 根元素用例 {len(rows)} 条，不一致 {len(failures)}")
    assert not failures, "\n".join(failures)
    assert len(rows) == XML_ROOT_CASES


def test_known_tika_behaviors() -> None:
    """固定几条调用方关心的 Tika 行为（它们同样出现在 detect_cases.tsv 里，这里写明意图）。"""
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
    cases: list[tuple[str, bytes, str | None, str]] = [
        ("空内容按文件名", b"", "a.png", "image/png"),
        ("空内容没有文件名", b"", None, filetype.OCTET_STREAM),
        ("内容是 SVG 文件名是 png，仍是 svg 的 magic", svg, "a.png", "image/svg+xml"),
        ("开头有空白的 SVG 不被识别为 svg", b"\n  " + svg, None, "text/plain"),
        ("路径取最后一段", b"", "dir/sub/a.png", "image/png"),
        ("文件名线索只能细分已识别的类型：text/plain 不会变成 image/png", b"hello", "a.png", "text/plain"),
        ("text/plain 可以细分为 text/csv", b"hello", "a.csv", "text/csv"),
        ("# 之前才是 path，扩展名在 fragment 里就丢失", b"", "a#b.png", filetype.OCTET_STREAM),
        ("fragment 之前的 path 才是文件名", b"", "a.png#x.txt", "image/png"),
        ("? 之后的 query 被丢弃", b"", "a.png?x=.txt", "image/png"),
        ("含空格不是合法 URI，整串当文件名", b"", "a b.png", "image/png"),
        ("%XX 按 UTF-8 解码后取最后一段", b"", "a%2Fb.png", "image/png"),
        ("非法的 % 转义不是合法 URI，整串当文件名", b"", "a%zz.png", "image/png"),
        ("scheme 不透明 URI 没有 path，文件名线索失效", b"", "a:b.png", filetype.OCTET_STREAM),
    ]
    for label, data, name, want in cases:
        assert filetype.detect(data, name) == want, label
    assert filetype.detect_by_name("   \u3000") == filetype.OCTET_STREAM
    assert filetype.detect_by_name("") == filetype.OCTET_STREAM
    assert filetype.is_scriptable("image/svg+xml")
    assert filetype.is_scriptable("TEXT/HTML")
    assert filetype.is_scriptable("application/xhtml+xml")
    assert not filetype.is_scriptable("application/vnd.openxmlformats-officedocument.wordprocessingml.document")


def test_lone_surrogate_names_behave_like_java_strings() -> None:
    """Java 字符串里的孤立代理项是普通 char：不影响 URI 解析与扩展名匹配。"""
    assert filetype.detect(b"", "\ud83d.png") == "image/png"
    assert filetype.detect(b"", "a😀.png") == "image/png"
    assert filetype.detect_by_name("\ud83d.PNG") == "image/png"


def test_constants() -> None:
    assert filetype.OCTET_STREAM == "application/octet-stream"
    assert filetype.DETECT_LIMIT == 256 * 1024


def test_detect_falls_back_to_name_on_internal_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """内部出错（Java 里捕获异常与 LinkageError 的分支）时退回只按文件名识别。"""
    real = get_default_mime_types()

    class Broken:
        def detect(self, data: bytes, name: str | None) -> object:
            raise RuntimeError("boom")

        def get_mime_type_by_name(self, name: str) -> object:
            return real.get_mime_type_by_name(name)

    # 包入口导出了同名函数 detect，模块本身从 sys.modules 取
    detect_module = importlib.import_module("app.infra.file.filetype.detect")
    monkeypatch.setattr(detect_module, "get_default_mime_types", lambda: Broken())
    assert filetype.detect(b"\x89PNG\r\n\x1a\n", "a.txt") == "text/plain"
    assert filetype.detect(b"\x89PNG\r\n\x1a\n", None) == filetype.OCTET_STREAM


def test_default_mime_types_is_loaded_once_across_threads() -> None:
    seen: list[MimeTypes] = []
    threads = [threading.Thread(target=lambda: seen.append(get_default_mime_types())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({id(m) for m in seen}) == 1


def test_detect_on_256k_head_is_fast() -> None:
    """256KiB 头部的识别要快：没有 magic 命中的文本与随机数据要把全部 magic 过一遍，是最慢的路径。"""
    get_default_mime_types()
    text = (b"hello world, this is plain text.\n" * 8000)[: filetype.DETECT_LIMIT]
    state, random = 1, bytearray()
    for _ in range(filetype.DETECT_LIMIT):
        state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
        random.append(state >> 24)
    ff_heavy = (b"\xff\xf0\x00\x00" * 70000)[: filetype.DETECT_LIMIT]
    samples = {
        "text": (text, "text/plain"),
        "random": (bytes(random), filetype.OCTET_STREAM),
        "ff_heavy": (ff_heavy, None),
        "svg": (b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>', "image/svg+xml"),
    }
    for label, (data, want) in samples.items():
        timings = []
        for _ in range(5):
            start = time.perf_counter()
            got = filetype.detect(data, None)
            timings.append(time.perf_counter() - start)
        median = sorted(timings)[len(timings) // 2]
        print(f"detect {label}: 中位 {median * 1000:.2f} ms，最慢 {max(timings) * 1000:.2f} ms")
        if want is not None:
            assert got == want
        # 目标是 20 ms 以内；测试机负载不定，只拦住数量级的退化
        assert median < 0.2, label


def test_java_regex_translation_keeps_java_semantics() -> None:
    """Java 与 Python 默认语义不同的几处：`.` 的行终止符、`\\s`、`\\b`、`(?i)` 与可变长度后行断言。"""
    dot = compile_lookingat("a.b").pattern
    assert dot.match("axb") and dot.match("a\x00b")
    assert not any(dot.match(f"a{c}b") for c in "\n\r\x85\u2028\u2029")
    dot_all = compile_lookingat("(?s)a.b").pattern
    assert all(dot_all.match(f"a{c}b") for c in "\n\r\x85\u2028\u2029")
    space = compile_lookingat(r"a\sb").pattern
    assert all(space.match(f"a{c}b") for c in " \t\n\x0b\f\r")
    assert not any(space.match(f"a{c}b") for c in "\x1c\x1f\x85\xa0\u2003")
    # `\b`：Latin-1 字母算单词字符，`²` 这类数字符号不算；开头的 `^` 被剥掉，由区域起点代替
    boundary = compile_lookingat(r"^ab\b").pattern
    assert boundary.match("ab") and boundary.match("ab\xb2") and not boundary.match("ab\xe9")
    # `(?i)` 只对 ASCII 字母生效
    ignore_case = compile_lookingat("(?i)k").pattern
    assert ignore_case.match("K") and not ignore_case.match("\u212a")
    # x-dbf 的可变长度后行断言：前面是一个 0 字节，其后跟 0 到 10 个非 0 字节
    lookbehind = compile_lookingat(r"(?s)^.{3}(?<=[\x00][^\x00]{0,10})x").pattern
    assert lookbehind.match("\x00ab" + "x") and lookbehind.match("\x00\x01\x02x") and not lookbehind.match("abcx")
    assert not compile_lookingat(r"(?s)^.{12}(?<=[\x00][^\x00]{0,10})x").pattern.match("\x00" + "a" * 11 + "x")
    with pytest.raises(UnsupportedRegexError):
        compile_lookingat(r"\p{Alpha}")


def test_cold_load_time() -> None:
    """首次解析内嵌的 tika-mimetypes.xml 的耗时（只记录，不设下限）。"""
    start = time.perf_counter()
    loaded = load_mime_types((PACKAGE_DIR / "tika-mimetypes.xml").read_bytes())
    elapsed = time.perf_counter() - start
    print(f"冷启动解析 tika-mimetypes.xml：{elapsed * 1000:.0f} ms，magic {len(loaded.magics)} 条")
    assert len(loaded.magics) == 849
    assert elapsed < 5


def escape_dump(text: str) -> str:
    """对应探针 DumpModel.esc：反斜杠与非可打印 ASCII 转成 \\uXXXX。"""
    parts: list[str] = []
    for unit in utf16_units(text):
        if unit == 0x5C:
            parts.append("\\\\")
        elif unit < 0x20 or unit > 0x7E:
            parts.append(f"\\u{unit:04x}")
        else:
            parts.append(chr(unit))
    return "".join(parts)


def build_model_dump(m: MimeTypes) -> str:
    """生成与 Java 探针 DumpModel 同格式的内部模型转储，用于逐行比对 magic 排序、root-XML、文件名模式和类型表。"""
    out: list[str] = []
    for i, mg in enumerate(m.magics):
        out.append(f"M\t{i}\t{mg.priority}\t{mg.size()}\t{mg.type.name}\t{escape_dump(mg.text)}\n")
    for i, x in enumerate(m.xmls):
        for r in x.root_xml:
            ns, local = r.namespace_uri or "null", r.local_name or "null"
            out.append(f"X\t{i}\t{x.name}\t{escape_dump(ns)}\t{escape_dump(local)}\n")
    for k in sorted(m.patterns.names, key=java_sort_key):
        out.append(f"N\t{escape_dump(k)}\t{m.patterns.names[k].name}\n")
    for k in sorted(m.patterns.extensions, key=java_sort_key):
        out.append(f"E\t{escape_dump(k)}\t{m.patterns.extensions[k].name}\n")
    for g in m.patterns.sorted_globs:
        out.append(f"G\t{escape_dump(g.key)}\t{g.type.name}\n")
    out.append(f"L\t{m.patterns.min_ext_len}\t{m.patterns.max_ext_len}\n")
    for k in sorted(m.types, key=java_sort_key):
        mt = m.types[k]
        sup = m.registry.get_supertype(mt.type)
        sup_str = "null" if sup is None else sup.text
        aliases = sorted(
            (a for a, canonical in m.registry.registry.items() if canonical.equals(mt.type) and a != mt.type.text),
            key=java_sort_key,
        )
        out.append(
            f"T\t{k}\t{mt.name}\t{'true' if mt.interpreted else 'false'}\t{','.join(mt.extensions)}\t{sup_str}\t"
            f"{','.join(aliases)}\n"
        )
    return "".join(out)


def test_model_dump_matches_java() -> None:
    """把解析 tika-mimetypes.xml 后的内部模型与 Java 探针 DumpModel 的转储比对（转储全文约 300KB，
    仓库里只保存 SHA-256）。

    设置环境变量 `TIKA_MODEL_DUMP` 指定输出路径可得到 Python 侧全文，与 Go 参照仓库里的
    `results/model-java.tsv` 用 diff 对照。"""
    dump = build_model_dump(get_default_mime_types())
    path = os.environ.get("TIKA_MODEL_DUMP")
    if path:
        Path(path).write_bytes(dump.encode("utf-8"))
    want = (TESTDATA / "model.sha256").read_text().strip()
    assert hashlib.sha256(dump.encode("utf-8")).hexdigest() == want, "内部模型转储与 Java 不一致"


def test_model_has_expected_shape() -> None:
    """magic 总数与 Go 参照的说明一致（849 条），并且没有被 Python 正则翻译漏掉的 magic。"""
    m = get_default_mime_types()
    assert len(m.magics) == 849


def test_module_cache_is_module_level() -> None:
    assert mime_types_module.get_default_mime_types() is get_default_mime_types()


# ---- 差分模糊测试：语料由 Go 参照的 Fuzz.java 随机生成并在 Java 侧实跑，默认不跑（语料较大不入库） ----

FUZZ_DIR = os.environ.get("TIKA_FUZZ_DIR")
fuzz = pytest.mark.skipif(not FUZZ_DIR, reason="未设置 TIKA_FUZZ_DIR，跳过差分模糊测试")


def _read_fuzz(name: str) -> list[list[str]]:
    assert FUZZ_DIR
    raw = (Path(FUZZ_DIR) / name).read_text(encoding="utf-8")
    return [line.split("\t") for line in raw.removesuffix("\n").split("\n")]


@fuzz
def test_fuzz_xml_root() -> None:
    failures = []
    for row in _read_fuzz("fuzz_xml.tsv"):
        data = bytes.fromhex(row[0])
        root = extract_root_element(data)
        got = "NULL" if root is None else f"{{{root.ns}}}{root.local}"
        if got != row[1]:
            failures.append(f"extract_root_element({data!r}) = {got}，Xerces 为 {row[1]}")
    assert not failures, "\n".join(failures[:30])


@fuzz
def test_fuzz_names() -> None:
    failures = []
    for row in _read_fuzz("fuzz_names.tsv"):
        name = unescape_tsv(row[0])
        got1, got2 = filetype.detect(b"", name), filetype.detect(b"hello", name)
        if got1 != row[1] or got2 != row[2]:
            failures.append(f"detect({row[0]!r}): 空内容 {got1!r} 文本 {got2!r}，Java 为 {row[1]!r} {row[2]!r}")
    assert not failures, "\n".join(failures[:30])


@fuzz
def test_fuzz_detect() -> None:
    failures = []
    for row in _read_fuzz("fuzz_detect.tsv"):
        data = bytes.fromhex(row[0])
        got = filetype.detect(data, unescape_tsv(row[1]))
        if got != row[2]:
            failures.append(f"detect({data.hex()}, {row[1]!r}) = {got!r}，Java 为 {row[2]!r}")
    assert not failures, "\n".join(failures[:30])
