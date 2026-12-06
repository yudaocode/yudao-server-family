"""对应 Tika 的 `MediaTypeRegistry`：记录别名与「子类 -> 父类」继承关系。

键都是规范化后的类型字符串（含参数），与 Java 里以 MediaType 做键等价。
"""

from __future__ import annotations

from .media_type import (
    APPLICATION_XML_TYPE,
    APPLICATION_ZIP_TYPE,
    EMPTY_TYPE,
    OCTET_STREAM_TYPE,
    TEXT_PLAIN_TYPE,
    MediaType,
    new_media_type_with_params,
)

# 防御继承环：Java 遇到环会栈溢出，这里按不是特化关系处理
_MAX_SUPER_TYPE_DEPTH = 256


class MediaTypeRegistry:
    def __init__(self) -> None:
        self.registry: dict[str, MediaType] = {}
        self.inheritance: dict[str, MediaType] = {}

    def add_type(self, media_type: MediaType) -> None:
        self.registry[media_type.text] = media_type

    def add_alias(self, media_type: MediaType, alias: MediaType) -> None:
        """把 alias 登记为 media_type 的别名。"""
        self.registry[alias.text] = media_type

    def add_super_type(self, media_type: MediaType, supertype: MediaType) -> None:
        self.inheritance[media_type.text] = supertype

    def normalize(self, media_type: MediaType) -> MediaType:
        """把别名换成规范类型，保留参数。"""
        base = media_type.base_type()
        canonical = self.registry.get(base.text) if base is not None else None
        if canonical is None:
            return media_type
        if media_type.has_parameters():
            return new_media_type_with_params(canonical, media_type.params)
        return canonical

    def is_specialization_of(self, a: MediaType, b: MediaType) -> bool:
        """对应 isSpecializationOf(a, b)：a 是 b 的真子类型。"""
        return self._is_instance_of(self.get_supertype(a), b, 0)

    def _is_instance_of(self, a: MediaType | None, b: MediaType, depth: int) -> bool:
        while a is not None and depth <= _MAX_SUPER_TYPE_DEPTH:
            if a.equals(b):
                return True
            a = self.get_supertype(a)
            depth += 1
        return False

    def get_supertype(self, media_type: MediaType) -> MediaType | None:
        """对应 getSupertype：先查显式继承，再按参数、+xml、+zip、text/*、*empty* 的隐式规则，最后都归到
        octet-stream。"""
        sup = self.inheritance.get(media_type.text)
        if sup is not None:
            return sup
        if media_type.has_parameters():
            return media_type.base_type()
        subtype = media_type.subtype()
        type_name = media_type.type_name()
        if subtype.endswith("+xml"):
            return APPLICATION_XML_TYPE
        if subtype.endswith("+zip"):
            return APPLICATION_ZIP_TYPE
        if type_name == "text" and not TEXT_PLAIN_TYPE.equals(media_type):
            return TEXT_PLAIN_TYPE
        if "empty" in type_name and not EMPTY_TYPE.equals(media_type):
            return EMPTY_TYPE
        if not OCTET_STREAM_TYPE.equals(media_type):
            return OCTET_STREAM_TYPE
        return None
