"""对应 Tika 的 `MimeTypes`（在只有 tika-core、没有额外 Detector 服务时，DefaultDetector 等价于它）。"""

from __future__ import annotations

import threading
from functools import cmp_to_key
from pathlib import Path

from .clause import Magic, compare_magic
from .media_type import (
    APPLICATION_XML_TYPE,
    OCTET_STREAM_TYPE,
    TEXT_HTML_TYPE,
    TEXT_PLAIN_TYPE,
    MediaType,
    parse_media_type,
)
from .mime_type import MimeType
from .patterns import Patterns
from .reader import MimeTypesReader
from .registry import MediaTypeRegistry
from .string_utils import java_compare
from .text_detector import detect_text
from .uri_utils import parse_uri
from .xml_root import extract_root_element

# tika-core 3.3.1 jar 里的 org/apache/tika/mime/tika-mimetypes.xml 原文，见同目录 NOTICE
_XML_PATH = Path(__file__).with_name("tika-mimetypes.xml")

# 对应 MimeTypes.getMinLength()：magic 与 XML 根元素只看文件头部 64KB
MAGIC_HEADER_LENGTH = 64 * 1024


class MimeTypeError(ValueError):
    """对应 MimeTypeException。"""


class MimeTypes:
    def __init__(self) -> None:
        self.registry = MediaTypeRegistry()
        self.types: dict[str, MimeType] = {}
        self.patterns = Patterns(self.registry)
        self.magics: list[Magic] = []
        self.xmls: list[MimeType] = []
        self.root_mime_type = MimeType(OCTET_STREAM_TYPE)
        self.text_mime_type = MimeType(TEXT_PLAIN_TYPE)
        self.html_mime_type = MimeType(TEXT_HTML_TYPE)
        self.xml_mime_type = MimeType(APPLICATION_XML_TYPE)
        self._html_magics: list[Magic] = []
        self.add(self.root_mime_type)
        self.add(self.text_mime_type)
        self.add(self.xml_mime_type)

    def add(self, mime_type: MimeType) -> None:
        self.registry.add_type(mime_type.type)
        self.types[mime_type.type.text] = mime_type

    def for_name_register(self, name: str) -> MimeType:
        """对应 MimeTypes.forName：按规范化后的名字查找，没有则新建并登记。仅用于载入 XML。"""
        parsed = parse_media_type(name)
        if parsed is None:
            raise MimeTypeError("Invalid media type name: " + name)
        existing = self.types.get(self.registry.normalize(parsed).text)
        if existing is not None:
            return existing
        mime = MimeType(parsed)
        self.add(mime)
        return mime

    def for_name(self, name: str) -> MimeType:
        """对应 MimeTypes.forName 的查询语义，但不登记新类型（Java 会把未知类型登记进全局表，这里不做：
        登记只会让表无限增长，且不影响任何识别结果）。"""
        parsed = parse_media_type(name)
        if parsed is None:
            raise MimeTypeError("Invalid media type name: " + name)
        existing = self.types.get(self.registry.normalize(parsed).text)
        return existing if existing is not None else MimeType(parsed)

    def init(self) -> None:
        """对应 MimeTypes.init：汇总所有类型的 magic 与 root-XML，并排序。"""
        self.magics = []
        self.xmls = []
        for name in sorted(self.types):
            mime = self.types[name]
            self.magics.extend(mime.magics)
            if mime.root_xml:
                self.xmls.append(mime)
        self.magics.sort(key=cmp_to_key(compare_magic))
        self.xmls.sort(key=cmp_to_key(lambda a, b: java_compare(a.name, b.name)))
        self.patterns.finish()
        self._html_magics = [mg for mg in self.magics if mg.type.type.equals(self.html_mime_type.type)]

    def get_mime_type_by_name(self, name: str) -> MimeType:
        """对应 MimeTypes.getMimeType(String)：先按原名，再按小写名，都不匹配则为 octet-stream。"""
        found = self.patterns.matches(name)
        if found is not None:
            return found
        found = self.patterns.matches(name.lower())
        if found is not None:
            return found
        return self.root_mime_type

    def get_mime_types(self, data: bytes) -> list[MimeType]:
        """对应 MimeTypes.getMimeType(byte[])：按 magic 优先级匹配，XML 与 HTML 再按根元素细分，
        没有任何 magic 命中时按文本统计兜底。data 最多 64KB。"""
        if not data:
            return [self.root_mime_type]
        result: list[MimeType] = []
        current_priority = -1
        for mg in self.magics:
            if 0 < current_priority > mg.priority:
                break
            if mg.eval(data):
                result.append(mg.type)
                current_priority = mg.priority
        if result:
            for i, matched in enumerate(result):
                name = matched.name
                if name not in ("application/xml", "text/html"):
                    continue
                root = extract_root_element(data)
                if root is not None:
                    for candidate in self.xmls:
                        if candidate.matches_xml(root.ns, root.local):
                            result[i] = candidate
                            break
                elif name == "application/xml":
                    # XML 的 magic 优先级高于 HTML：走到这里可能是不合法 XML 的 HTML（TIKA-2419），先单独试 HTML 的
                    # magic，否则判为格式不正确的 XML，降为 text/plain
                    is_html = any(mg.eval(data) for mg in self._html_magics)
                    result[i] = self.html_mime_type if is_html else self.text_mime_type
            return result
        if detect_text(data, MAGIC_HEADER_LENGTH):
            return [self.text_mime_type]
        return [self.root_mime_type]

    def apply_hint(self, possible: list[MimeType], hint: MimeType) -> list[MimeType]:
        """对应 MimeTypes.applyHint：线索类型与某个候选相同或是其子类型时，用线索替换；否则保持候选。"""
        if not possible:
            return [hint]
        for candidate in possible:
            if hint.type.equals(candidate.type) or self.registry.is_specialization_of(hint.type, candidate.type):
                return [hint]
        return possible

    def detect(self, data: bytes, resource_name: str | None) -> MediaType:
        """对应 Tika.detect(byte[], name) 经 CompositeDetector 到 MimeTypes.detect 的全过程：读取头部 64KB 做 magic
        匹配，再把文件名当线索细分。resource_name 为 None 表示不带文件名。"""
        if len(data) > MAGIC_HEADER_LENGTH:
            data = data[:MAGIC_HEADER_LENGTH]
        possible = self.get_mime_types(data)

        if resource_name is not None:
            name, is_http, has_name = _resource_name_for_hint(resource_name)
            if has_name:
                hint = self.get_mime_type_by_name(name)
                # 服务端脚本（php、jsp 等）的扩展名在 http(s) 地址里不可信
                if not (is_http and hint.interpreted):
                    possible = self.apply_hint(possible, hint)

        detected = possible[0].type if possible else OCTET_STREAM_TYPE
        # CompositeDetector：只有比 octet-stream 更具体的结果才采用
        if self.registry.is_specialization_of(detected, OCTET_STREAM_TYPE):
            return detected
        return OCTET_STREAM_TYPE


def _resource_name_for_hint(resource_name: str) -> tuple[str, bool, bool]:
    """对应 MimeTypes.detect 里从 resourceName 取文件名的步骤：先当 URI 解析，取解码后 path 的最后一段；
    不合法的 URI 直接用原字符串。返回 (名字, 是否 http(s), 是否有名字)。"""
    parsed = parse_uri(resource_name)
    if parsed is None:
        return resource_name, False, True
    is_http = parsed.has_scheme and parsed.scheme.startswith("http")
    if not parsed.has_path:
        return "", is_http, False
    path = parsed.path
    slash = path.rfind("/")
    if slash + 1 < len(path):
        return path[slash + 1 :], is_http, True
    return "", is_http, False


def load_mime_types(xml_data: bytes) -> MimeTypes:
    """对应 MimeTypesFactory.create：读取 XML 后调用 init 固定 magic 与 root-XML 的顺序。"""
    mime_types = MimeTypes()
    MimeTypesReader(mime_types).read(xml_data)
    mime_types.init()
    return mime_types


_default: MimeTypes | None = None
_default_lock = threading.Lock()


def get_default_mime_types() -> MimeTypes:
    """对应 MimeTypes.getDefaultMimeTypes()：首次调用时解析内嵌的 tika-mimetypes.xml，之后复用。"""
    global _default
    loaded = _default
    if loaded is None:
        with _default_lock:
            if _default is None:
                _default = load_mime_types(_XML_PATH.read_bytes())
            loaded = _default
    return loaded
