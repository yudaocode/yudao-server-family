"""对应 Tika 的 `MimeType`：一个媒体类型及其 magic、root-XML、扩展名。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .media_type import MediaType

if TYPE_CHECKING:
    from .clause import Magic


class RootXml:
    """对应 `MimeType.RootXML`：按根元素的命名空间与本地名匹配 XML 类型。"""

    __slots__ = ("local_name", "namespace_uri")

    def __init__(self, namespace_uri: str, local_name: str) -> None:
        self.namespace_uri = namespace_uri
        self.local_name = local_name

    def matches(self, namespace_uri: str, local_name: str) -> bool:
        """空的命名空间与空串等价，本地名要求完全相等。"""
        if self.namespace_uri:
            if self.namespace_uri != namespace_uri:
                return False
        elif namespace_uri:
            return False
        if self.local_name:
            return self.local_name == local_name
        return local_name == ""


class MimeType:
    __slots__ = ("extensions", "interpreted", "magics", "root_xml", "type")

    def __init__(self, media_type: MediaType) -> None:
        self.type = media_type
        self.magics: list[Magic] = []
        self.root_xml: list[RootXml] = []
        self.extensions: list[str] = []
        self.interpreted = False

    @property
    def name(self) -> str:
        return self.type.text

    def add_extension(self, ext: str) -> None:
        """对应 MimeType.addExtension：保持登记顺序，重复的不再加入。"""
        if ext not in self.extensions:
            self.extensions.append(ext)

    def get_extension(self) -> str:
        """对应 MimeType.getExtension：第一个登记的扩展名（含点），没有则空串。"""
        return self.extensions[0] if self.extensions else ""

    def add_root_xml(self, namespace_uri: str, local_name: str) -> None:
        if not namespace_uri and not local_name:
            raise ValueError("filetype: Both namespaceURI and localName cannot be empty")
        self.root_xml.append(RootXml(namespace_uri, local_name))

    def matches_xml(self, namespace_uri: str, local_name: str) -> bool:
        return any(x.matches(namespace_uri, local_name) for x in self.root_xml)

    def add_magic(self, magic: Magic | None) -> None:
        if magic is not None:
            self.magics.append(magic)
