"""邮件模板正文的 Jsoup 处理：对应 MailTemplateServiceImpl#formatMailTemplateContent 在参数替换之后的步骤。

整篇文档按 Jsoup.parse、片段按 Jsoup.parseBodyFragment 解析，prettyPrint(false) 输出，<pre> 改写为 <div>。
标准库 html.parser 的树构建与 Jsoup 1.24.1 差异很大（Jsoup 保留 <html>/<head> 之间的空白、保留 CR、<?...?> 解析成
处理指令、无参数属性与 attr="" 输出不同、</body> 之后的空白放到 </html> 之后、noscript 当作普通标记解析、SVG 自闭合
记忆等），因此这里经由 Go 参照（go/internal/system/mail/jsoup.go）逐段移植 Jsoup 的 Tokeniser、HtmlTreeBuilder、
HtmlTreeBuilderState 与 Printer，只用标准库。命名实体表取 html.entities.html5：带分号的 2125 个名字与 Jsoup 一一对应
（含 Go 标准库缺少、Go 参照手工补上的 nGt、nLt），不带分号的 106 个名字即 Jsoup 的 base 转义集。
期望值来自 Jsoup 1.24.1 的实测输出，差分测试见 tests/system/test_mail_jsoup.py（8743 个用例逐字节一致）。

移植自 Jsoup 1.24.1：Copyright (c) 2009-2026 Jonathan Hedley <https://jsoup.org/>，MIT 许可，全文见同目录 NOTICE。

与 Go 参照的差别：
  - Python 的 str 按码点存储，孤立代理项（JSON 里的 \\ud800 或字符引用 &#xD800;）就是 U+D800..U+DFFF 码点，
    不需要 Go 的 WTF-8 编码。文本与属性值输出时，相邻的高低代理项合成一个补充字符（Java 里本来就是一个合法的
    补充字符），其余孤立代理项写成 &#x..;，与 Jsoup 一致；script、style 等原始文本与注释里的孤立代理项原样保留
    （同 Java 的 String），调用方编码成 UTF-8 时需自行处理。
  - Python 没有非法 UTF-8 字节的问题（输入已是 str）。
  - 树的遍历与输出改成迭代，深嵌套不受 Python 递归深度限制。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from html.entities import html5
from typing import Final

# Java PATTERN_HTML_DOCUMENT：CASE_INSENSITIVE 只折叠 ASCII，\s 为 [ \t\n\x0B\f\r]
_DOCUMENT_PATTERN: Final = re.compile(r"<(?:!doctype|html|head|body)[ \t\n\x0b\f\r/>]", re.IGNORECASE | re.ASCII)


def format_html(content: str) -> str:
    """formatMailTemplateContent 中参数替换之后的步骤。

    空串原样返回；命中 PATTERN_HTML_DOCUMENT 时整篇解析并输出整篇，否则按 body 片段解析并只输出 body 的内部 HTML。
    所有 <pre> 改为不带属性的 <div>，<pre> 内恰好只有一个 <code> 子元素时同时清除 <code> 的属性。
    """
    if content == "":
        return content
    if _DOCUMENT_PATTERN.search(content):
        root, seen = _parse_document(content)
    else:
        root, seen = _parse_body_fragment(content)
    _rewrite_pre(root)
    return _print_nodes(root.children, seen)


def _rewrite_pre(root: _Node) -> None:
    """按文档顺序处理 document.select("pre")：先收集再改写，与 Jsoup 的 Elements 快照一致。"""
    pres: list[_Node] = []
    stack: list[_Node] = [root]
    while stack:
        node = stack.pop()
        if node is not root and node.norm == "pre":
            pres.append(node)
        stack.extend(c for c in reversed(node.children) if c.kind == _ELEMENT)
    for pre in pres:
        if len(pre.children) == 1 and pre.children[0].kind == _ELEMENT and pre.children[0].norm == "code":
            pre.children[0].attrs = []
        pre.name = pre.norm = "div"
        pre.attrs = []


# ========== DOM ==========

_DOCUMENT: Final = 0
_ELEMENT: Final = 1
_TEXT: Final = 2
_DATA: Final = 3  # script、style 等的原始文本，输出不转义
_CDATA: Final = 4  # <![CDATA[...]]>（仅外来内容里出现）
_COMMENT: Final = 5
_PI: Final = 6  # 处理指令 <?target data?>
_DOCTYPE: Final = 7

_NS_HTML: Final = "html"
_NS_SVG: Final = "svg"
_NS_MATH: Final = "math"

# 属性：(key, val, has_val)；has_val 为 False 对应 Jsoup 的 null 值（`<p foo>` 的 foo），输出时折叠成不带等号的形式
_Attr = tuple[str, str, bool]


class _Node:
    __slots__ = (
        "attrs",
        "children",
        "data",
        "dt_name",
        "kind",
        "name",
        "norm",
        "ns",
        "opts",
        "parent",
        "pub_sys",
        "public_id",
        "quirks",
        "system_id",
        "target",
    )

    def __init__(self, kind: int, data: str = "") -> None:
        self.kind = kind
        self.parent: _Node | None = None
        self.children: list[_Node] = []
        # 元素：name 为输出的标签名，norm 为小写名，ns 为命名空间，opts 为 HtmlTagOptions 的位
        self.name = ""
        self.norm = ""
        self.ns = ""
        self.opts = 0
        self.attrs: list[_Attr] = []
        # 文本、注释、数据、处理指令的内容；处理指令的 target
        self.data = data
        self.target = ""
        # doctype：pub_sys 为 "PUBLIC"/"SYSTEM"（未出现时为空）
        self.dt_name = ""
        self.pub_sys = ""
        self.public_id = ""
        self.system_id = ""
        self.quirks = False  # 仅 Document：怪异模式

    def index_of(self, child: _Node) -> int:
        children = self.children
        for i in range(len(children) - 1, -1, -1):
            if children[i] is child:
                return i
        return -1

    def detach(self) -> None:
        """Node.remove()。"""
        parent = self.parent
        if parent is None:
            return
        i = parent.index_of(self)
        if i >= 0:
            del parent.children[i]
        self.parent = None

    def append_child(self, child: _Node) -> None:
        """Element.appendChild：先从原父节点摘下。"""
        child.detach()
        child.parent = self
        self.children.append(child)

    def append_children(self, nodes: list[_Node]) -> None:
        """Element.appendChildren(list)：先复制列表，再逐个移动。"""
        for child in list(nodes):
            self.append_child(child)

    def before(self, child: _Node) -> None:
        """Node.before(node)：node 插到自己之前（node 已先摘下）。"""
        parent = self.parent
        assert parent is not None
        child.detach()
        i = parent.index_of(self)
        child.parent = parent
        parent.children.insert(i, child)

    def has_attr(self, key: str) -> bool:
        return any(a[0] == key for a in self.attrs)

    def attr_of(self, key: str) -> str:
        """Element.attr(key)：按 ASCII 忽略大小写取值，缺失或 null 时为空串。"""
        for a in self.attrs:
            if _equal_fold(a[0], key):
                return a[1]
        return ""

    def is_html(self) -> bool:
        return self.ns == _NS_HTML

    def is_html_named(self, name: str) -> bool:
        return self.ns == _NS_HTML and self.norm == name

    def is_data_tag(self) -> bool:
        """tag.is(Tag.Data)：HTML 的 iframe、noembed、noframes、script、style、xmp 与 SVG 的 script。"""
        if self.ns == _NS_HTML:
            return self.norm in _DATA_TAGS
        if self.ns == _NS_SVG:
            return self.norm == "script"
        return False


def _element(name: str, norm: str, ns: str, attrs: list[_Attr] | None = None) -> _Node:
    el = _Node(_ELEMENT)
    el.name = name
    el.norm = norm
    el.ns = ns
    el.opts = _options(norm, ns)
    if attrs:
        el.attrs = attrs
    return el


_LOWER: Final = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _lower(s: str) -> str:
    """Normalizer.asciiLowerCase：只折叠 ASCII。"""
    return s.lower() if s.isascii() else s.translate(_LOWER)


def _equal_fold(a: str, b: str) -> bool:
    return a == b or (len(a) == len(b) and _lower(a) == _lower(b))


_WS: Final = frozenset(" \t\n\f\r")
_WS_CHARS: Final = " \t\n\f\r"


def _is_blank(s: str) -> bool:
    """StringUtil.isBlank：空串或只含 HTML 空白。"""
    return not s.strip(_WS_CHARS)


# ========== 标签表 ==========

_VOID_TAGS: Final = frozenset(
    "meta link base frame img br wbr embed hr input keygen col area basefont bgsound param source track".split()
)
_DATA_TAGS: Final = frozenset("iframe noembed noframes script style xmp".split())
_RCDATA_TAGS: Final = frozenset(("title", "textarea"))
_SCOPE_TAGS: Final = frozenset("applet caption html marquee object select table td template th".split())
_MATH_SCOPE: Final = frozenset("annotation-xml mi mn mo ms mtext".split())
_SVG_SCOPE: Final = frozenset(("desc", "foreignobject", "title"))
_LIST_SCOPE: Final = frozenset(("ol", "ul"))
_BUTTON_SCOPE: Final = frozenset(("button",))
_TABLE_SCOPE: Final = frozenset(("html", "table", "template"))
_IMPLIED_END: Final = frozenset("dd dt li optgroup option p rb rp rt rtc".split())
_THOROUGH: Final = frozenset(
    "caption colgroup dd dt li optgroup option p rb rp rt rtc tbody td tfoot th thead tr".split()
)
_SPECIAL_TAGS: Final = frozenset(
    (
        "address applet area article aside base basefont bgsound blockquote body br button caption center col colgroup "
        "dd details dir div dl dt embed fieldset figcaption figure footer form frame frameset h1 h2 h3 h4 h5 h6 head "
        "header hgroup hr html iframe img input keygen li link listing main marquee menu meta nav noembed noframes "
        "noscript object ol p param plaintext pre script search section select source style summary table tbody td "
        "template textarea tfoot th thead title tr track ul wbr xmp"
    ).split()
)

# HtmlTagOptions 的位
_OPT_SCOPE: Final = 1
_OPT_LIST_SCOPE: Final = 2
_OPT_BUTTON_SCOPE: Final = 4
_OPT_TABLE_SCOPE: Final = 8
_OPT_IMPLIED_END: Final = 16
_OPT_THOROUGH: Final = 32
_OPT_SPECIAL: Final = 64

_OPTIONS_CACHE: dict[tuple[str, str], int] = {}


def _options(norm: str, ns: str) -> int:
    key = (norm, ns)
    cached = _OPTIONS_CACHE.get(key)
    if cached is not None:
        return cached
    opts = 0
    if ns == _NS_HTML:
        if norm in _IMPLIED_END:
            opts |= _OPT_IMPLIED_END
        if norm in _THOROUGH:
            opts |= _OPT_THOROUGH
        if norm in _SCOPE_TAGS:
            opts |= _OPT_SCOPE
        if norm in _LIST_SCOPE:
            opts |= _OPT_LIST_SCOPE
        if norm in _BUTTON_SCOPE:
            opts |= _OPT_BUTTON_SCOPE
        if norm in _TABLE_SCOPE:
            opts |= _OPT_TABLE_SCOPE
        if norm in _SPECIAL_TAGS:
            opts |= _OPT_SPECIAL
    elif ns == _NS_MATH:
        if norm in _MATH_SCOPE:
            opts |= _OPT_SCOPE | _OPT_SPECIAL
    elif ns == _NS_SVG and norm in _SVG_SCOPE:
        opts |= _OPT_SCOPE | _OPT_SPECIAL
    if len(_OPTIONS_CACHE) < 4096:
        _OPTIONS_CACHE[key] = opts
    return opts


# ========== 输出（Printer，prettyPrint=false，HTML 语法，base 转义，UTF-8） ==========


def _print_nodes(nodes: list[_Node], seen: set[str]) -> str:
    """seen 为解析中见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享）。"""
    out: list[str] = []
    stack: list[_Node | str] = list(reversed(nodes))
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
            continue
        n = item
        kind = n.kind
        if kind == _TEXT:
            out.append(_escape(n.data, False))
        elif kind == _DATA:
            out.append(n.data)
        elif kind == _CDATA:
            out.append("<![CDATA[" + n.data + "]]>")
        elif kind == _COMMENT:
            out.append("<!--" + n.data + "-->")
        elif kind == _PI:
            out.append("<?" + n.target + " " + n.data + "?>")
        elif kind == _DOCTYPE:
            out.append(_doctype_html(n))
        elif kind == _ELEMENT:
            out.append("<" + n.name)
            if n.attrs:
                _attributes(out, n.attrs)
            void = n.ns == _NS_HTML and n.norm in _VOID_TAGS
            if not n.children or void:
                if n.ns != _NS_HTML and (n.ns + ":" + n.name) in seen:
                    out.append(" />")
                elif void:
                    out.append(">")
                else:
                    out.append("></" + n.name + ">")
                continue
            out.append(">")
            # pre、listing、textarea 的首个换行会被解析器吞掉，保留下来的开头换行补一个
            if n.ns == _NS_HTML and n.norm in ("pre", "listing", "textarea"):
                first = n.children[0]
                if (first.kind in (_TEXT, _CDATA)) and first.data[:1] in ("\n", "\r"):
                    out.append("\n")
            stack.append("</" + n.name + ">")
            stack.extend(reversed(n.children))
    return "".join(out)


def _doctype_html(n: _Node) -> str:
    """DocumentType#outerHtmlHead：没有 PUBLIC/SYSTEM 标识时写小写 <!doctype。"""
    parts = ["<!doctype" if _is_blank(n.public_id) and _is_blank(n.system_id) else "<!DOCTYPE"]
    if not _is_blank(n.dt_name):
        parts.append(" " + n.dt_name)
    if not _is_blank(n.pub_sys):
        parts.append(" " + n.pub_sys)
    if not _is_blank(n.public_id):
        parts.append(' "' + n.public_id + '"')
    if not _is_blank(n.system_id):
        q = "'" if '"' in n.system_id else '"'
        parts.append(" " + q + n.system_id + q)
    parts.append(">")
    return "".join(parts)


# Attribute.booleanAttributes
_BOOLEAN_ATTRS: Final = frozenset(
    (
        "allowfullscreen async autofocus checked compact declare default defer disabled formnovalidate hidden inert "
        "ismap itemscope multiple muted nohref noresize noshade novalidate nowrap open readonly required reversed "
        "seamless selected sortable truespeed typemustmatch"
    ).split()
)

_BAD_KEY_RUN: Final = re.compile("[\x00-\x1f\x7f-\x9f \"'/=]+")


def _valid_key(key: str) -> str:
    """Attribute.getValidKey(key, html)。"""
    if key == "":
        return "_"
    return _BAD_KEY_RUN.sub("_", key)


def _attributes(out: list[str], attrs: list[_Attr]) -> None:
    """Attributes#html：非法属性名按 [\\x00-\\x1f\\x7f-\\x9f "'/=]+ 替换成 _，
    替换后与已有名字（忽略大小写）重名时前面再补 _。"""
    used: set[str] | None = None
    for key, val, has_val in attrs:
        valid = _valid_key(key)
        if valid != key:
            if used is None:
                used = {_lower(b[0]) for b in attrs}
            while _lower(valid) in used:
                valid = "_" + valid
            used.add(_lower(valid))
        out.append(" " + valid)
        collapse = not has_val or ((val == "" or _equal_fold(val, valid)) and _lower(valid) in _BOOLEAN_ATTRS)
        if not collapse:
            out.append('="' + _escape(val, True) + '"')


_ESCAPES: Final = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "\xa0": "&nbsp;"}
_SURROGATES: Final = "[\ud800-\udbff][\udc00-\udfff]|[\ud800-\udfff]"
_ESCAPE_TEXT: Final = re.compile("[&<>\xa0\x00-\x08\x0b\x0c\x0e-\x1f]|" + _SURROGATES)
_ESCAPE_ATTR: Final = re.compile('[&<>"\xa0\x00-\x08\x0b\x0c\x0e-\x1f]|' + _SURROGATES)


def _escape_match(m: re.Match[str]) -> str:
    s = m.group()
    if len(s) == 2:
        # 高代理项后紧跟低代理项：Java 里是一个合法的补充字符
        return chr(0x10000 + ((ord(s[0]) - 0xD800) << 10) + (ord(s[1]) - 0xDC00))
    replaced = _ESCAPES.get(s)
    if replaced is not None:
        return replaced
    return f"&#x{ord(s):x};"


def _escape(s: str, in_attr: bool) -> str:
    """Entities.escape（base 模式、UTF-8）：& < > 与 U+00A0 转义；属性里还转义 "；
    小于 0x20（制表、换行、回车除外）与孤立代理项写成 &#x..;。"""
    return (_ESCAPE_ATTR if in_attr else _ESCAPE_TEXT).sub(_escape_match, s)


def _entity_chars(name: str) -> str | None:
    """Entities.codepointsForName：html5 表带分号的名字与 Jsoup 的 2125 个实体名一一对应。"""
    return html5.get(name + ";")


# Jsoup 的 base 转义集（也是不带分号也能识别的 106 个传统实体）
_BASE_ENTITIES: Final = frozenset(
    (
        "AElig AMP Aacute Acirc Agrave Aring Atilde Auml COPY Ccedil ETH Eacute Ecirc Egrave Euml GT Iacute Icirc "
        "Igrave Iuml LT Ntilde Oacute Ocirc Ograve Oslash Otilde Ouml QUOT REG THORN Uacute Ucirc Ugrave Uuml Yacute "
        "aacute acirc acute aelig agrave amp aring atilde auml brvbar ccedil cedil cent copy curren deg divide eacute "
        "ecirc egrave eth euml frac12 frac14 frac34 gt iacute icirc iexcl igrave iquest iuml laquo lt macr micro "
        "middot nbsp not ntilde oacute ocirc ograve ordf ordm oslash otilde ouml para plusmn pound quot raquo reg sect "
        "shy sup1 sup2 sup3 szlig thorn times uacute ucirc ugrave uml uuml yacute yen yuml"
    ).split()
)


def _find_base_prefix(name: str) -> str:
    """Entities.findPrefix：输入的最长 base 实体名前缀。"""
    for n in range(len(name), 0, -1):
        if name[:n] in _BASE_ENTITIES:
            return name[:n]
    return ""


# ========== Token ==========

_T_DOCTYPE: Final = 0
_T_START: Final = 1
_T_END: Final = 2
_T_COMMENT: Final = 3
_T_CHAR: Final = 4
_T_EOF: Final = 5

_MAX_ATTRIBUTES: Final = 512


class _Buf:
    """TokenData：has 区分「没有数据」与「空串」。"""

    __slots__ = ("has", "s")

    def __init__(self) -> None:
        self.has = False
        self.s = ""

    def reset(self) -> None:
        self.has = False
        self.s = ""

    def set(self, s: str) -> None:
        self.has = True
        self.s = s

    def add(self, s: str) -> None:
        self.has = True
        self.s += s


class _Token:
    __slots__ = (
        "attr_list",
        "attr_name",
        "attr_value",
        "attrs",
        "bogus",
        "data",
        "doc_name",
        "empty_attr_value",
        "force_quirks",
        "has_null",
        "is_cdata",
        "is_pi",
        "name",
        "norm",
        "pub_id",
        "pub_sys",
        "self_closing",
        "sys_id",
        "target",
        "typ",
    )

    def __init__(self, typ: int) -> None:
        self.typ = typ
        # 标签：name 为标签名（保留输入大小写），norm 为小写名
        self.name = _Buf()
        self.norm = ""
        self.self_closing = False
        self.attrs: list[_Attr] = []
        self.attr_list = False  # 对应 Java attributes != null
        self.attr_name = _Buf()
        self.attr_value = _Buf()
        self.empty_attr_value = False
        # 字符、注释（含处理指令）
        self.data = _Buf()
        self.has_null = False
        self.is_cdata = False
        self.bogus = False
        self.is_pi = False
        self.target = _Buf()
        # doctype
        self.doc_name = _Buf()
        self.pub_sys = ""
        self.pub_id = _Buf()
        self.sys_id = _Buf()
        self.force_quirks = False

    def set_name(self, name: str) -> _Token:
        self.name.set(name)
        self.norm = _lower(name)
        return self

    def append_tag_name(self, s: str) -> None:
        self.name.add(s.replace("\x00", "\ufffd"))
        self.norm = _lower(self.name.s)

    def reset_pending_attr(self) -> None:
        self.attr_name.reset()
        self.attr_value.reset()
        self.empty_attr_value = False

    def new_attribute(self) -> None:
        """Token.Tag#newAttribute：结算上一个待定属性（总数不超过 512，同名属性由建元素时去重）。"""
        self.attr_list = True
        if self.attr_name.has and len(self.attrs) < _MAX_ATTRIBUTES:
            name = self.attr_name.s
            if name != "":
                if self.attr_value.has:
                    self.attrs.append((name, self.attr_value.s, True))
                else:
                    self.attrs.append((name, "", self.empty_attr_value))
        self.reset_pending_attr()

    def finalise_tag(self) -> None:
        if self.attr_name.has:
            self.new_attribute()

    def has_attr_ignore_case(self, key: str) -> bool:
        return any(_equal_fold(a[0], key) for a in self.attrs)

    def attr_get(self, key: str) -> str:
        """Attributes.get(key)：区分大小写，null 值按空串。"""
        for a in self.attrs:
            if a[0] == key:
                return a[1]
        return ""

    def normalize_nulls(self, replace: bool) -> None:
        if not self.has_null:
            return
        self.data.set(self.data.s.replace("\x00", "\ufffd" if replace else ""))
        self.has_null = False

    def reset_char(self) -> None:
        self.data.reset()
        self.has_null = False
        self.is_cdata = False


def _start_token(name: str) -> _Token:
    return _Token(_T_START).set_name(name)


def _end_token(name: str) -> _Token:
    return _Token(_T_END).set_name(name)


# ========== Tokeniser ==========

(
    _TS_DATA,
    _TS_DATA_WHITESPACE,
    _TS_CHAR_REF_IN_DATA,
    _TS_RCDATA,
    _TS_CHAR_REF_IN_RCDATA,
    _TS_RAWTEXT,
    _TS_SCRIPT_DATA,
    _TS_PLAINTEXT,
    _TS_TAG_OPEN,
    _TS_END_TAG_OPEN,
    _TS_TAG_NAME,
    _TS_RCDATA_LT,
    _TS_RCDATA_END_TAG_OPEN,
    _TS_RCDATA_END_TAG_NAME,
    _TS_RAWTEXT_LT,
    _TS_RAWTEXT_END_TAG_OPEN,
    _TS_RAWTEXT_END_TAG_NAME,
    _TS_SCRIPT_LT,
    _TS_SCRIPT_END_TAG_OPEN,
    _TS_SCRIPT_END_TAG_NAME,
    _TS_SCRIPT_ESCAPE_START,
    _TS_SCRIPT_ESCAPE_START_DASH,
    _TS_SCRIPT_ESCAPED,
    _TS_SCRIPT_ESCAPED_DASH,
    _TS_SCRIPT_ESCAPED_DASH_DASH,
    _TS_SCRIPT_ESCAPED_LT,
    _TS_SCRIPT_ESCAPED_END_TAG_OPEN,
    _TS_SCRIPT_ESCAPED_END_TAG_NAME,
    _TS_SCRIPT_DOUBLE_ESCAPE_START,
    _TS_SCRIPT_DOUBLE_ESCAPED,
    _TS_SCRIPT_DOUBLE_ESCAPED_DASH,
    _TS_SCRIPT_DOUBLE_ESCAPED_DASH_DASH,
    _TS_SCRIPT_DOUBLE_ESCAPED_LT,
    _TS_SCRIPT_DOUBLE_ESCAPE_END,
    _TS_BEFORE_ATTR_NAME,
    _TS_ATTR_NAME,
    _TS_AFTER_ATTR_NAME,
    _TS_BEFORE_ATTR_VALUE,
    _TS_ATTR_VALUE_DOUBLE,
    _TS_ATTR_VALUE_SINGLE,
    _TS_ATTR_VALUE_UNQUOTED,
    _TS_AFTER_ATTR_VALUE_QUOTED,
    _TS_SELF_CLOSING,
    _TS_BOGUS_COMMENT,
    _TS_MARKUP_DECL_OPEN,
    _TS_PI_OPEN,
    _TS_PI_TARGET,
    _TS_AFTER_PI_TARGET,
    _TS_PI_DATA,
    _TS_PI_QUESTIONABLE,
    _TS_COMMENT_START,
    _TS_COMMENT_START_DASH,
    _TS_COMMENT,
    _TS_COMMENT_END_DASH,
    _TS_COMMENT_END,
    _TS_COMMENT_END_BANG,
    _TS_DOCTYPE,
    _TS_BEFORE_DOCTYPE_NAME,
    _TS_DOCTYPE_NAME,
    _TS_AFTER_DOCTYPE_NAME,
    _TS_AFTER_DOCTYPE_PUBLIC_KEYWORD,
    _TS_BEFORE_DOCTYPE_PUBLIC_ID,
    _TS_DOCTYPE_PUBLIC_ID_DOUBLE,
    _TS_DOCTYPE_PUBLIC_ID_SINGLE,
    _TS_AFTER_DOCTYPE_PUBLIC_ID,
    _TS_BETWEEN_PUB_AND_SYS,
    _TS_AFTER_DOCTYPE_SYSTEM_KEYWORD,
    _TS_BEFORE_DOCTYPE_SYSTEM_ID,
    _TS_DOCTYPE_SYSTEM_ID_DOUBLE,
    _TS_DOCTYPE_SYSTEM_ID_SINGLE,
    _TS_AFTER_DOCTYPE_SYSTEM_ID,
    _TS_BOGUS_DOCTYPE,
    _TS_CDATA_SECTION,
) = range(73)

_EOF: Final = "\uffff"  # CharacterReader.EOF：输入里真有 U+FFFF 时同样被当作 EOF
_NUL: Final = "\x00"
_REPL: Final = "\ufffd"

# Tokeniser.win1252Extensions（0x80 起 32 项）
_WIN1252: Final = (
    0x20AC, 0x0081, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
    0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008D, 0x017D, 0x008F,
    0x0090, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
    0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x009D, 0x017E, 0x0178,
)  # fmt: skip

# consumeWhile / consumeToAny 用到的字符集
_RX_DATA: Final = re.compile("[^&<\x00]*")
_RX_TAG_NAME: Final = re.compile("[^\t\n\r\f />]*")
_RX_ALPHA: Final = re.compile("[a-zA-Z]*")
_RX_ALPHA_DIGIT: Final = re.compile("[a-zA-Z]*[0-9]*")
_RX_WS: Final = re.compile("[ \t\n\f\r]*")
_RX_HEX: Final = re.compile("[0-9a-fA-F]*")
_RX_DIGIT: Final = re.compile("[0-9]*")
_RX_RAW: Final = re.compile("[^<\x00]*")
_RX_NOT_NUL: Final = re.compile("[^\x00]*")
_RX_SCRIPT_ESCAPED: Final = re.compile("[^-<\x00]*")
_RX_ATTR_NAME: Final = re.compile("[^\t\n\f\r \"'/<=>?]*")
_RX_ATTR_UNQUOTED: Final = re.compile("[^\x00\t\n\f\r \"&'<=>`]*")
_RX_ATTR_DOUBLE: Final = re.compile('[^\x00&"]*')
_RX_ATTR_SINGLE: Final = re.compile("[^\x00&']*")
_RX_BOGUS_COMMENT: Final = re.compile("[^>\x00]*")
_RX_COMMENT: Final = re.compile("[^-\x00]*")
_RX_CDATA: Final = re.compile("[^\\]\x00]*")

_WS_OR_SOLIDUS_GT: Final = frozenset("\t\n\r\f />")
_CHAR_REF_STOP: Final = frozenset("\t\n\r\f <&")


def _is_alpha(c: str) -> bool:
    return ("a" <= c <= "z") or ("A" <= c <= "Z")


def _is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def _is_pi_target_char(c: str) -> bool:
    return _is_alpha(c) or _is_digit(c) or c == "-" or c == "_"


def _is_custom_end_tag_name_char(c: str) -> bool:
    return c != "<" and c != "/" and c != ">" and c not in _WS


class _Tokenizer:
    __slots__ = (
        "char_pending",
        "comment_pending",
        "data_buffer",
        "doctype_pending",
        "emit_pending",
        "has_last_start",
        "inp",
        "last_start_tag",
        "n",
        "pi_pending",
        "pos",
        "state",
        "tag_pending",
        "tb",
    )

    def __init__(self, inp: str, tb: _Builder) -> None:
        self.inp = inp
        self.n = len(inp)
        self.pos = 0
        self.state = _TS_DATA
        self.emit_pending: _Token | None = None
        self.char_pending = _Token(_T_CHAR)
        self.tag_pending = _Token(_T_START)
        self.comment_pending = _Token(_T_COMMENT)
        self.doctype_pending = _Token(_T_DOCTYPE)
        self.pi_pending = _Token(_T_COMMENT)
        self.last_start_tag = ""
        self.has_last_start = False
        self.data_buffer = _Buf()
        self.tb = tb

    # ----- CharacterReader -----

    def is_empty(self) -> bool:
        return self.pos >= self.n

    def cur(self) -> str:
        p = self.pos
        if 0 <= p < self.n:
            return self.inp[p]
        return _EOF

    def consume(self) -> str:
        c = self.cur()
        self.pos += 1
        return c

    def unconsume(self) -> None:
        self.pos -= 1

    def advance(self) -> None:
        self.pos += 1

    def matches(self, c: str) -> bool:
        return self.pos < self.n and self.inp[self.pos] == c

    def matches_any(self, chars: frozenset[str]) -> bool:
        return self.pos < self.n and self.inp[self.pos] in chars

    def matches_ascii_alpha(self) -> bool:
        return self.pos < self.n and _is_alpha(self.inp[self.pos])

    def matches_digit(self) -> bool:
        return self.pos < self.n and _is_digit(self.inp[self.pos])

    def matches_seq(self, seq: str, fold: bool) -> bool:
        end = self.pos + len(seq)
        if end > self.n:
            return False
        chunk = self.inp[self.pos : end]
        if chunk == seq:
            return True
        return fold and _lower(chunk) == _lower(seq)

    def match_consume(self, seq: str) -> bool:
        if self.matches_seq(seq, False):
            self.pos += len(seq)
            return True
        return False

    def match_consume_ignore_case(self, seq: str) -> bool:
        if self.matches_seq(seq, True):
            self.pos += len(seq)
            return True
        return False

    def take(self, rx: re.Pattern[str]) -> str:
        """consumeWhile：读取匹配字符集的连续字符（已到末尾时不移动位置）。"""
        start = self.pos
        if start >= self.n:
            return ""
        m = rx.match(self.inp, start)
        end = m.end() if m else start
        self.pos = end
        return self.inp[start:end]

    # ----- Tokeniser 本体 -----

    def transition(self, s: int) -> None:
        self.state = s

    def advance_transition(self, s: int) -> None:
        self.state = s
        self.pos += 1

    def read(self) -> _Token:
        """Tokeniser#read：返回下一个令牌；排队的标记要等已缓冲的文本先返回。"""
        while self.emit_pending is None:
            _TS_HANDLERS[self.state](self)
        token = self.emit_pending
        if token is not self.char_pending and self.char_pending.data.has:
            return self.char_pending
        self.emit_pending = None
        return token

    def read_whitespace(self) -> _Token:
        """Tokeniser#readWhitespace：先把前导空白单独作为一个字符令牌。"""
        if self.state == _TS_DATA and self.emit_pending is None:
            self.transition(_TS_DATA_WHITESPACE)
        return self.read()

    def emit_characters(self) -> None:
        self.emit_pending = self.char_pending

    def emit_token(self, tok: _Token) -> None:
        self.emit_pending = tok
        if tok.typ == _T_START:
            self.last_start_tag = tok.norm
            self.has_last_start = True

    def emit_str(self, s: str) -> None:
        if s == "":
            return
        self.char_pending.data.add(s)

    def emit_char(self, c: str) -> None:
        self.char_pending.data.add(c)
        if c == _NUL:
            self.char_pending.has_null = True

    def emit_chars(self, cps: str) -> None:
        if cps[0] == _NUL:
            self.char_pending.has_null = True
        self.char_pending.data.add(cps)

    def emit_tag_pending(self) -> None:
        self.tag_pending.finalise_tag()
        self.emit_token(self.tag_pending)

    def create_tag_pending(self, start: bool) -> None:
        self.tag_pending = _Token(_T_START if start else _T_END)

    def create_comment_pending(self) -> None:
        self.comment_pending = _Token(_T_COMMENT)

    def create_bogus_comment_pending(self) -> None:
        self.comment_pending = _Token(_T_COMMENT)
        self.comment_pending.bogus = True

    def emit_comment_pending(self) -> None:
        self.emit_token(self.comment_pending)

    def create_doctype_pending(self) -> None:
        self.doctype_pending = _Token(_T_DOCTYPE)

    def emit_doctype_pending(self) -> None:
        self.emit_token(self.doctype_pending)

    def create_pi_pending(self) -> None:
        self.pi_pending = _Token(_T_COMMENT)
        self.pi_pending.is_pi = True

    def emit_pi_pending(self) -> None:
        self.emit_token(self.pi_pending)

    def emit_eof(self) -> None:
        self.emit_token(_Token(_T_EOF))

    def create_temp_buffer(self) -> None:
        self.data_buffer.reset()

    def is_cdata_allowed(self) -> bool:
        tb = self.tb
        return tb.has_current_element() and tb.current_el_ns() != _NS_HTML

    def is_appropriate_end_tag_token(self) -> bool:
        return self.has_last_start and self.tag_pending.norm == self.last_start_tag

    def is_appropriate_end_tag_prefix(self, nxt: str) -> bool:
        if not self.has_last_start:
            return False
        cand = self.tag_pending.norm
        n = len(cand)
        if "A" <= nxt <= "Z":
            nxt = nxt.lower()
        last = self.last_start_tag
        return n < len(last) and last.startswith(cand) and last[n] == nxt

    def ignore_leading_lf(self) -> None:
        """Tokeniser#ignoreLeadingLf：吞掉 pre、listing、textarea 开始标签后的第一个换行（含解码为 LF 的引用）。"""
        if self.matches("\r") or self.matches("\n"):
            if self.consume() == "\r":
                self.match_consume("\n")
        elif self.matches("&"):
            if self.peek_char_ref() != "\n":
                return
            self.advance()
            self.char_ref("", False)

    def peek_char_ref(self) -> str | None:
        """在当前 '&' 处试探字符引用，不移动位置。"""
        saved = self.pos
        self.pos += 1
        cps = self.char_ref("", False)
        self.pos = saved
        return cps

    def is_whitespace_reference(self) -> bool:
        cps = self.peek_char_ref()
        if cps is None:
            return False
        return all(c in _WS for c in cps)

    def char_ref(self, additional: str, in_attribute: bool) -> str | None:
        """Tokeniser#consumeCharacterReference：调用时 '&' 已经消费；
        成功返回解码出的 1 或 2 个字符，失败返回 None 并回到 '&' 之后。"""
        if self.is_empty():
            return None
        if additional != "" and additional == self.cur():
            return None
        if self.matches_any(_CHAR_REF_STOP):
            return None
        mark = self.pos
        if self.match_consume("#"):
            is_hex = self.match_consume_ignore_case("X")
            num_ref = self.take(_RX_HEX if is_hex else _RX_DIGIT)
            if num_ref == "":
                self.pos = mark
                return None
            self.match_consume(";")
            # Integer.valueOf(s, base)：溢出视为无效
            digits = num_ref.lstrip("0")
            if len(digits) > 10:
                return _REPL
            val = int(digits, 16 if is_hex else 10) if digits else 0
            if val > 0x7FFFFFFF or val > 0x10FFFF or val == 0:
                return _REPL
            if 0x80 <= val < 0x80 + len(_WIN1252):
                val = _WIN1252[val - 0x80]
            return chr(val)
        name_ref = self.take(_RX_ALPHA_DIGIT)
        looks_legit = self.matches(";")
        found = name_ref in _BASE_ENTITIES
        chars = ""
        if not found:
            got = _entity_chars(name_ref)
            if got is not None and looks_legit:
                found, chars = True, got
        if not found:
            self.pos = mark
            if in_attribute:
                return None
            prefix = _find_base_prefix(name_ref)
            if prefix == "":
                return None
            self.match_consume(prefix)
            name_ref = prefix
        if in_attribute and (self.matches_ascii_alpha() or self.matches_digit() or self.matches("=")):
            self.pos = mark
            return None
        self.match_consume(";")
        if chars == "":
            chars = _entity_chars(name_ref) or ""
        return chars

    def read_char_ref(self, nxt: int) -> None:
        c = self.char_ref("", False)
        if c is None:
            self.emit_char("&")
        else:
            self.emit_chars(c)
        self.transition(nxt)

    def read_raw_data(self, adv: int) -> None:
        c = self.cur()
        if c == "<":
            self.advance_transition(adv)
        elif c == _NUL:
            self.advance()
            self.emit_char(_REPL)
        elif c == _EOF:
            self.emit_eof()
        else:
            self.emit_str(self.take(_RX_RAW))

    def read_end_tag(self, end_tag_name_state: int, text_state: int) -> None:
        if self.matches_ascii_alpha():
            self.create_tag_pending(False)
            self.transition(end_tag_name_state)
        else:
            self.emit_str("</")
            self.transition(text_state)

    def handle_data_end_tag(self, else_transition: int) -> None:
        if self.matches_ascii_alpha():
            self.tag_pending.append_tag_name(self.take(_RX_ALPHA))
            return
        if not self.is_empty():
            c = self.cur()
            if _is_custom_end_tag_name_char(c) and self.is_appropriate_end_tag_prefix(c):
                self.advance()
                self.tag_pending.append_tag_name(c)
                return
        if self.is_appropriate_end_tag_token() and not self.is_empty():
            c = self.cur()
            if c in _WS:
                self.advance()
                self.transition(_TS_BEFORE_ATTR_NAME)
                return
            if c == "/":
                self.advance()
                self.transition(_TS_SELF_CLOSING)
                return
            if c == ">":
                self.advance()
                self.emit_tag_pending()
                self.transition(_TS_DATA)
                return
        self.emit_str("</")
        self.emit_str(self.tag_pending.name.s)
        self.transition(else_transition)

    def handle_data_double_escape_tag(self, primary: int, fallback: int) -> None:
        if self.matches_ascii_alpha():
            name = self.take(_RX_ALPHA)
            self.data_buffer.add(_lower(name))
            self.emit_str(name)
            return
        c = self.consume()
        if c in _WS_OR_SOLIDUS_GT:
            self.transition(primary if self.data_buffer.s == "script" else fallback)
            self.emit_char(c)
        else:
            self.unconsume()
            self.transition(fallback)

    # ----- TokeniserState#read，每个状态一个方法 -----

    def s_data(self) -> None:
        c = self.cur()
        if c == "&":
            self.advance_transition(_TS_CHAR_REF_IN_DATA)
        elif c == "<":
            self.advance_transition(_TS_TAG_OPEN)
        elif c == _NUL:
            self.emit_char(self.consume())
        elif c == _EOF:
            self.emit_eof()
        else:
            self.emit_str(self.take(_RX_DATA))

    def s_data_whitespace(self) -> None:
        c = self.cur()
        if c in _WS:
            self.emit_str(self.take(_RX_WS))
        elif c == "&" and self.is_whitespace_reference():
            self.advance()
            ref = self.char_ref("", False)
            assert ref is not None
            self.emit_chars(ref)
        else:
            self.transition(_TS_DATA)
            if c != _NUL and self.char_pending.data.has:
                self.emit_characters()

    def s_char_ref_in_data(self) -> None:
        self.read_char_ref(_TS_DATA)

    def s_rcdata(self) -> None:
        c = self.cur()
        if c == "&":
            self.advance_transition(_TS_CHAR_REF_IN_RCDATA)
        elif c == "<":
            self.advance_transition(_TS_RCDATA_LT)
        elif c == _NUL:
            self.advance()
            self.emit_char(_REPL)
        elif c == _EOF:
            self.emit_eof()
        else:
            self.emit_str(self.take(_RX_DATA))

    def s_char_ref_in_rcdata(self) -> None:
        self.read_char_ref(_TS_RCDATA)

    def s_rawtext(self) -> None:
        self.read_raw_data(_TS_RAWTEXT_LT)

    def s_script_data(self) -> None:
        self.read_raw_data(_TS_SCRIPT_LT)

    def s_plaintext(self) -> None:
        c = self.cur()
        if c == _NUL:
            self.advance()
            self.emit_char(_REPL)
        elif c == _EOF:
            self.emit_eof()
        else:
            self.emit_str(self.take(_RX_NOT_NUL))

    def s_tag_open(self) -> None:
        c = self.cur()
        if c == "!":
            self.advance_transition(_TS_MARKUP_DECL_OPEN)
        elif c == "/":
            self.advance_transition(_TS_END_TAG_OPEN)
        elif c == "?":
            self.advance_transition(_TS_PI_OPEN)
        elif self.matches_ascii_alpha():
            self.create_tag_pending(True)
            self.transition(_TS_TAG_NAME)
        else:
            self.emit_char("<")
            self.transition(_TS_DATA)

    def s_end_tag_open(self) -> None:
        if self.is_empty():
            self.emit_str("</")
            self.transition(_TS_DATA)
        elif self.matches_ascii_alpha():
            self.create_tag_pending(False)
            self.transition(_TS_TAG_NAME)
        elif self.matches(">"):
            self.advance_transition(_TS_DATA)
        else:
            self.create_bogus_comment_pending()
            self.transition(_TS_BOGUS_COMMENT)

    def s_tag_name(self) -> None:
        self.tag_pending.append_tag_name(self.take(_RX_TAG_NAME))
        c = self.consume()
        if c in _WS:
            self.transition(_TS_BEFORE_ATTR_NAME)
        elif c == "/":
            self.transition(_TS_SELF_CLOSING)
        elif c == ">":
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        elif c == _NUL:
            self.tag_pending.append_tag_name(_REPL)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            self.tag_pending.append_tag_name(c)

    def s_rcdata_lt(self) -> None:
        if self.matches("/"):
            self.advance_transition(_TS_RCDATA_END_TAG_OPEN)
        else:
            self.emit_char("<")
            self.transition(_TS_RCDATA)

    def s_rcdata_end_tag_open(self) -> None:
        self.read_end_tag(_TS_RCDATA_END_TAG_NAME, _TS_RCDATA)

    def s_rcdata_end_tag_name(self) -> None:
        self.handle_data_end_tag(_TS_RCDATA)

    def s_rawtext_lt(self) -> None:
        if self.matches("/"):
            self.advance_transition(_TS_RAWTEXT_END_TAG_OPEN)
        else:
            self.emit_char("<")
            self.transition(_TS_RAWTEXT)

    def s_rawtext_end_tag_open(self) -> None:
        self.read_end_tag(_TS_RAWTEXT_END_TAG_NAME, _TS_RAWTEXT)

    def s_rawtext_end_tag_name(self) -> None:
        self.handle_data_end_tag(_TS_RAWTEXT)

    def s_script_lt(self) -> None:
        c = self.cur()
        if c == "/":
            self.advance()
            self.transition(_TS_SCRIPT_END_TAG_OPEN)
        elif c == "!":
            self.advance()
            self.emit_str("<!")
            self.transition(_TS_SCRIPT_ESCAPE_START)
        else:
            self.emit_char("<")
            self.transition(_TS_SCRIPT_DATA)

    def s_script_end_tag_open(self) -> None:
        self.read_end_tag(_TS_SCRIPT_END_TAG_NAME, _TS_SCRIPT_DATA)

    def s_script_end_tag_name(self) -> None:
        self.handle_data_end_tag(_TS_SCRIPT_DATA)

    def s_script_escape_start(self) -> None:
        if self.matches("-"):
            self.emit_char("-")
            self.advance_transition(_TS_SCRIPT_ESCAPE_START_DASH)
        else:
            self.transition(_TS_SCRIPT_DATA)

    def s_script_escape_start_dash(self) -> None:
        if self.matches("-"):
            self.emit_char("-")
            self.advance_transition(_TS_SCRIPT_ESCAPED_DASH_DASH)
        else:
            self.transition(_TS_SCRIPT_DATA)

    def s_script_escaped(self) -> None:
        if self.is_empty():
            self.transition(_TS_DATA)
            return
        c = self.cur()
        if c == "-":
            self.emit_char("-")
            self.advance_transition(_TS_SCRIPT_ESCAPED_DASH)
        elif c == "<":
            self.advance_transition(_TS_SCRIPT_ESCAPED_LT)
        elif c == _NUL:
            self.advance()
            self.emit_char(_REPL)
        else:
            self.emit_str(self.take(_RX_SCRIPT_ESCAPED))

    def s_script_escaped_dash(self) -> None:
        if self.is_empty():
            self.transition(_TS_DATA)
            return
        c = self.consume()
        if c == "-":
            self.emit_char(c)
            self.transition(_TS_SCRIPT_ESCAPED_DASH_DASH)
        elif c == "<":
            self.transition(_TS_SCRIPT_ESCAPED_LT)
        elif c == _NUL:
            self.emit_char(_REPL)
            self.transition(_TS_SCRIPT_ESCAPED)
        else:
            self.emit_char(c)
            self.transition(_TS_SCRIPT_ESCAPED)

    def s_script_escaped_dash_dash(self) -> None:
        if self.is_empty():
            self.transition(_TS_DATA)
            return
        c = self.consume()
        if c == "-":
            self.emit_char(c)
        elif c == "<":
            self.transition(_TS_SCRIPT_ESCAPED_LT)
        elif c == ">":
            self.emit_char(c)
            self.transition(_TS_SCRIPT_DATA)
        elif c == _NUL:
            self.emit_char(_REPL)
            self.transition(_TS_SCRIPT_ESCAPED)
        else:
            self.emit_char(c)
            self.transition(_TS_SCRIPT_ESCAPED)

    def s_script_escaped_lt(self) -> None:
        if self.matches_ascii_alpha():
            self.create_temp_buffer()
            self.data_buffer.add(_lower(self.cur()))
            self.emit_char("<")
            self.emit_char(self.cur())
            self.advance_transition(_TS_SCRIPT_DOUBLE_ESCAPE_START)
        elif self.matches("/"):
            self.advance_transition(_TS_SCRIPT_ESCAPED_END_TAG_OPEN)
        else:
            self.emit_char("<")
            self.transition(_TS_SCRIPT_ESCAPED)

    def s_script_escaped_end_tag_open(self) -> None:
        self.read_end_tag(_TS_SCRIPT_ESCAPED_END_TAG_NAME, _TS_SCRIPT_ESCAPED)

    def s_script_escaped_end_tag_name(self) -> None:
        self.handle_data_end_tag(_TS_SCRIPT_ESCAPED)

    def s_script_double_escape_start(self) -> None:
        self.handle_data_double_escape_tag(_TS_SCRIPT_DOUBLE_ESCAPED, _TS_SCRIPT_ESCAPED)

    def s_script_double_escaped(self) -> None:
        c = self.cur()
        if c == "-":
            self.emit_char(c)
            self.advance_transition(_TS_SCRIPT_DOUBLE_ESCAPED_DASH)
        elif c == "<":
            self.emit_char(c)
            self.advance_transition(_TS_SCRIPT_DOUBLE_ESCAPED_LT)
        elif c == _NUL:
            self.advance()
            self.emit_char(_REPL)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            self.emit_str(self.take(_RX_SCRIPT_ESCAPED))

    def s_script_double_escaped_dash(self) -> None:
        c = self.consume()
        if c == "-":
            self.emit_char(c)
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED_DASH_DASH)
        elif c == "<":
            self.emit_char(c)
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED_LT)
        elif c == _NUL:
            self.emit_char(_REPL)
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            self.emit_char(c)
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED)

    def s_script_double_escaped_dash_dash(self) -> None:
        c = self.consume()
        if c == "-":
            self.emit_char(c)
        elif c == "<":
            self.emit_char(c)
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED_LT)
        elif c == ">":
            self.emit_char(c)
            self.transition(_TS_SCRIPT_DATA)
        elif c == _NUL:
            self.emit_char(_REPL)
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            self.emit_char(c)
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED)

    def s_script_double_escaped_lt(self) -> None:
        if self.matches("/"):
            self.emit_char("/")
            self.create_temp_buffer()
            self.advance_transition(_TS_SCRIPT_DOUBLE_ESCAPE_END)
        else:
            self.transition(_TS_SCRIPT_DOUBLE_ESCAPED)

    def s_script_double_escape_end(self) -> None:
        self.handle_data_double_escape_tag(_TS_SCRIPT_ESCAPED, _TS_SCRIPT_DOUBLE_ESCAPED)

    def s_before_attr_name(self) -> None:
        c = self.consume()
        tag = self.tag_pending
        if c in _WS:
            pass
        elif c == "/":
            self.transition(_TS_SELF_CLOSING)
        elif c == ">":
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        elif c == _NUL:
            self.unconsume()
            tag.new_attribute()
            self.transition(_TS_ATTR_NAME)
        elif c == _EOF:
            self.transition(_TS_DATA)
        elif c in ('"', "'", "="):
            tag.new_attribute()
            tag.attr_name.add(c)
            self.transition(_TS_ATTR_NAME)
        else:
            tag.new_attribute()
            self.unconsume()
            self.transition(_TS_ATTR_NAME)

    def s_attr_name(self) -> None:
        tag = self.tag_pending
        tag.attr_name.add(self.take(_RX_ATTR_NAME).replace(_NUL, _REPL))
        c = self.consume()
        if c in _WS:
            self.transition(_TS_AFTER_ATTR_NAME)
        elif c == "/":
            self.transition(_TS_SELF_CLOSING)
        elif c == "=":
            self.transition(_TS_BEFORE_ATTR_VALUE)
        elif c == ">":
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:  # " ' < ? 以及其它：并入属性名
            tag.attr_name.add(c)

    def s_after_attr_name(self) -> None:
        c = self.consume()
        tag = self.tag_pending
        if c in _WS:
            pass
        elif c == "/":
            self.transition(_TS_SELF_CLOSING)
        elif c == "=":
            self.transition(_TS_BEFORE_ATTR_VALUE)
        elif c == ">":
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        elif c == _NUL:
            tag.attr_name.add(_REPL)
            self.transition(_TS_ATTR_NAME)
        elif c == _EOF:
            self.transition(_TS_DATA)
        elif c in ('"', "'", "<"):
            tag.new_attribute()
            tag.attr_name.add(c)
            self.transition(_TS_ATTR_NAME)
        else:
            tag.new_attribute()
            self.unconsume()
            self.transition(_TS_ATTR_NAME)

    def s_before_attr_value(self) -> None:
        c = self.cur()
        if c in _WS:
            self.advance()
        elif c == '"':
            self.advance()
            self.transition(_TS_ATTR_VALUE_DOUBLE)
        elif c == "'":
            self.advance()
            self.transition(_TS_ATTR_VALUE_SINGLE)
        elif c == _EOF:
            self.emit_eof()
            self.transition(_TS_DATA)
        elif c == ">":
            self.advance()
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        else:
            self.transition(_TS_ATTR_VALUE_UNQUOTED)

    def s_attr_value_double(self) -> None:
        self.quoted_attr_value('"', _RX_ATTR_DOUBLE)

    def s_attr_value_single(self) -> None:
        self.quoted_attr_value("'", _RX_ATTR_SINGLE)

    def quoted_attr_value(self, quote: str, rx: re.Pattern[str]) -> None:
        """AttributeValue_doubleQuoted / singleQuoted。"""
        tag = self.tag_pending
        v = self.take(rx)
        if v != "":
            tag.attr_value.add(v)
        else:
            tag.empty_attr_value = True
        c = self.consume()
        if c == quote:
            self.transition(_TS_AFTER_ATTR_VALUE_QUOTED)
        elif c == "&":
            ref = self.char_ref(quote, True)
            tag.attr_value.add("&" if ref is None else ref)
        elif c == _NUL:
            tag.attr_value.add(_REPL)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            tag.attr_value.add(c)

    def s_attr_value_unquoted(self) -> None:
        tag = self.tag_pending
        v = self.take(_RX_ATTR_UNQUOTED)
        if v != "":
            tag.attr_value.add(v)
        c = self.consume()
        if c in _WS:
            self.transition(_TS_BEFORE_ATTR_NAME)
        elif c == "&":
            ref = self.char_ref(">", True)
            tag.attr_value.add("&" if ref is None else ref)
        elif c == ">":
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        elif c == _NUL:
            tag.attr_value.add(_REPL)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            tag.attr_value.add(c)

    def s_after_attr_value_quoted(self) -> None:
        c = self.consume()
        if c in _WS:
            self.transition(_TS_BEFORE_ATTR_NAME)
        elif c == "/":
            self.transition(_TS_SELF_CLOSING)
        elif c == ">":
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            self.unconsume()
            self.transition(_TS_BEFORE_ATTR_NAME)

    def s_self_closing(self) -> None:
        c = self.consume()
        if c == ">":
            self.tag_pending.self_closing = True
            self.emit_tag_pending()
            self.transition(_TS_DATA)
        elif c == _EOF:
            self.transition(_TS_DATA)
        else:
            self.unconsume()
            self.transition(_TS_BEFORE_ATTR_NAME)

    def s_bogus_comment(self) -> None:
        self.comment_pending.data.add(self.take(_RX_BOGUS_COMMENT))
        if self.cur() == _NUL:
            self.advance()
            self.comment_pending.data.add(_REPL)
            return
        nxt = self.cur()
        if nxt == ">" or nxt == _EOF:
            self.consume()
            self.emit_comment_pending()
            self.transition(_TS_DATA)

    def s_markup_decl_open(self) -> None:
        if self.match_consume("--"):
            self.create_comment_pending()
            self.transition(_TS_COMMENT_START)
        elif self.match_consume_ignore_case("DOCTYPE"):
            self.transition(_TS_DOCTYPE)
        elif self.match_consume("[CDATA["):
            if self.is_cdata_allowed():
                self.create_temp_buffer()
                self.transition(_TS_CDATA_SECTION)
            else:
                self.create_bogus_comment_pending()
                self.comment_pending.data.add("[CDATA[")
                self.transition(_TS_BOGUS_COMMENT)
        else:
            self.create_bogus_comment_pending()
            self.transition(_TS_BOGUS_COMMENT)

    def s_pi_open(self) -> None:
        if self.matches_ascii_alpha() or self.matches("_"):
            self.create_pi_pending()
            self.transition(_TS_PI_TARGET)
        elif self.is_empty():
            self.emit_eof()
        else:
            self.create_bogus_comment_pending()
            self.comment_pending.data.add("?")
            self.transition(_TS_BOGUS_COMMENT)

    def s_pi_target(self) -> None:
        c = self.cur()
        if c in _WS or c == "?" or c == ">":
            target = self.pi_pending.target.s
            if _equal_fold(target, "xml") or _equal_fold(target, "xml-stylesheet"):
                self.create_bogus_comment_pending()
                self.comment_pending.data.add("?" + target)
                self.transition(_TS_BOGUS_COMMENT)
            else:
                self.transition(_TS_AFTER_PI_TARGET)
        elif self.is_empty():
            self.emit_eof()
        elif _is_pi_target_char(c):
            self.pi_pending.target.add(self.consume())
        else:
            self.create_bogus_comment_pending()
            self.comment_pending.data.add("?" + self.pi_pending.target.s)
            self.transition(_TS_BOGUS_COMMENT)

    def s_after_pi_target(self) -> None:
        if self.cur() in _WS:
            self.advance()
        else:
            self.transition(_TS_PI_DATA)

    def s_pi_data(self) -> None:
        c = self.cur()
        if c == "?":
            self.advance()
            self.transition(_TS_PI_QUESTIONABLE)
        elif c == ">":
            self.advance()
            self.transition(_TS_DATA)
            self.emit_pi_pending()
        elif self.is_empty():
            self.emit_eof()
        else:
            self.pi_pending.data.add(self.consume())

    def s_pi_questionable(self) -> None:
        if self.matches(">"):
            self.advance()
            self.transition(_TS_DATA)
            self.emit_pi_pending()
        elif self.is_empty():
            self.emit_eof()
        else:
            self.pi_pending.data.add("?")
            self.transition(_TS_PI_DATA)

    def s_comment_start(self) -> None:
        c = self.consume()
        if c == "-":
            self.transition(_TS_COMMENT_START_DASH)
        elif c == _NUL:
            self.comment_pending.data.add(_REPL)
            self.transition(_TS_COMMENT)
        elif c == ">" or c == _EOF:
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        else:
            self.unconsume()
            self.transition(_TS_COMMENT)

    def s_comment_start_dash(self) -> None:
        c = self.cur()
        if c == "-":
            self.advance()
            self.transition(_TS_COMMENT_END)
        elif c == ">":
            self.advance()
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        elif c == _EOF:
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        else:
            self.comment_pending.data.add("-")
            self.transition(_TS_COMMENT)

    def s_comment(self) -> None:
        c = self.cur()
        if c == "-":
            self.advance_transition(_TS_COMMENT_END_DASH)
        elif c == _NUL:
            self.advance()
            self.comment_pending.data.add(_REPL)
        elif c == _EOF:
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        else:
            self.comment_pending.data.add(self.take(_RX_COMMENT))

    def s_comment_end_dash(self) -> None:
        c = self.consume()
        if c == "-":
            self.transition(_TS_COMMENT_END)
        elif c == _NUL:
            self.comment_pending.data.add("-" + _REPL)
            self.transition(_TS_COMMENT)
        elif c == _EOF:
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        else:
            self.comment_pending.data.add("-" + c)
            self.transition(_TS_COMMENT)

    def s_comment_end(self) -> None:
        c = self.consume()
        if c == ">":
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        elif c == _NUL:
            self.comment_pending.data.add("--" + _REPL)
            self.transition(_TS_COMMENT)
        elif c == "!":
            self.transition(_TS_COMMENT_END_BANG)
        elif c == "-":
            self.comment_pending.data.add("-")
        elif c == _EOF:
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        else:
            self.comment_pending.data.add("--" + c)
            self.transition(_TS_COMMENT)

    def s_comment_end_bang(self) -> None:
        c = self.consume()
        if c == "-":
            self.comment_pending.data.add("--!")
            self.transition(_TS_COMMENT_END_DASH)
        elif c == ">":
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        elif c == _NUL:
            self.comment_pending.data.add("--!" + _REPL)
            self.transition(_TS_COMMENT)
        elif c == _EOF:
            self.emit_comment_pending()
            self.transition(_TS_DATA)
        else:
            self.comment_pending.data.add("--!" + c)
            self.transition(_TS_COMMENT)

    # ----- doctype -----

    def doctype_quirk(self) -> None:
        self.doctype_pending.force_quirks = True
        self.emit_doctype_pending()
        self.transition(_TS_DATA)

    def s_doctype(self) -> None:
        c = self.cur()
        if c in _WS:
            self.advance_transition(_TS_BEFORE_DOCTYPE_NAME)
        elif c == ">":
            self.transition(_TS_BEFORE_DOCTYPE_NAME)
        elif c == _EOF:
            self.create_doctype_pending()
            self.doctype_quirk()
        else:
            self.transition(_TS_BEFORE_DOCTYPE_NAME)

    def s_before_doctype_name(self) -> None:
        if self.matches_ascii_alpha():
            self.create_doctype_pending()
            self.transition(_TS_DOCTYPE_NAME)
            return
        c = self.cur()
        if c in _WS:
            self.advance()
        elif c == _NUL:
            self.create_doctype_pending()
            self.doctype_pending.doc_name.add(_REPL)
            self.advance_transition(_TS_DOCTYPE_NAME)
        elif c == ">":
            self.create_doctype_pending()
            self.doctype_pending.force_quirks = True
            self.advance()
            self.emit_doctype_pending()
            self.transition(_TS_DATA)
        elif c == _EOF:
            self.create_doctype_pending()
            self.doctype_quirk()
        else:
            self.create_doctype_pending()
            self.doctype_pending.doc_name.add(c)
            self.advance_transition(_TS_DOCTYPE_NAME)

    def s_doctype_name(self) -> None:
        d = self.doctype_pending
        if self.matches_ascii_alpha():
            d.doc_name.add(self.take(_RX_ALPHA))
            return
        c = self.consume()
        if c == ">":
            self.emit_doctype_pending()
            self.transition(_TS_DATA)
        elif c in _WS:
            self.transition(_TS_AFTER_DOCTYPE_NAME)
        elif c == _NUL:
            d.doc_name.add(_REPL)
        elif c == _EOF:
            self.doctype_quirk()
        else:
            d.doc_name.add(c)

    def s_after_doctype_name(self) -> None:
        d = self.doctype_pending
        if self.is_empty():
            self.doctype_quirk()
        elif self.matches_any(_WS):
            self.advance()
        elif self.matches(">"):
            self.emit_doctype_pending()
            self.advance_transition(_TS_DATA)
        elif self.match_consume_ignore_case("PUBLIC"):
            d.pub_sys = "PUBLIC"
            self.transition(_TS_AFTER_DOCTYPE_PUBLIC_KEYWORD)
        elif self.match_consume_ignore_case("SYSTEM"):
            d.pub_sys = "SYSTEM"
            self.transition(_TS_AFTER_DOCTYPE_SYSTEM_KEYWORD)
        else:
            d.force_quirks = True
            self.transition(_TS_BOGUS_DOCTYPE)

    def doctype_bogus(self) -> None:
        self.unconsume()
        self.doctype_pending.force_quirks = True
        self.transition(_TS_BOGUS_DOCTYPE)

    def s_after_doctype_public_keyword(self) -> None:
        c = self.consume()
        if c in _WS:
            self.transition(_TS_BEFORE_DOCTYPE_PUBLIC_ID)
        elif c == '"':
            self.transition(_TS_DOCTYPE_PUBLIC_ID_DOUBLE)
        elif c == "'":
            self.transition(_TS_DOCTYPE_PUBLIC_ID_SINGLE)
        elif c == ">" or c == _EOF:
            self.doctype_quirk()
        else:
            self.doctype_bogus()

    def s_before_doctype_public_id(self) -> None:
        c = self.consume()
        if c in _WS:
            pass
        elif c == '"':
            self.transition(_TS_DOCTYPE_PUBLIC_ID_DOUBLE)
        elif c == "'":
            self.transition(_TS_DOCTYPE_PUBLIC_ID_SINGLE)
        elif c == ">" or c == _EOF:
            self.doctype_quirk()
        else:
            self.doctype_bogus()

    def s_doctype_public_id_double(self) -> None:
        self.doctype_id(self.doctype_pending.pub_id, '"', _TS_AFTER_DOCTYPE_PUBLIC_ID)

    def s_doctype_public_id_single(self) -> None:
        self.doctype_id(self.doctype_pending.pub_id, "'", _TS_AFTER_DOCTYPE_PUBLIC_ID)

    def s_after_doctype_public_id(self) -> None:
        c = self.consume()
        if c in _WS:
            self.transition(_TS_BETWEEN_PUB_AND_SYS)
        elif c == ">":
            self.emit_doctype_pending()
            self.transition(_TS_DATA)
        elif c == '"':
            self.transition(_TS_DOCTYPE_SYSTEM_ID_DOUBLE)
        elif c == "'":
            self.transition(_TS_DOCTYPE_SYSTEM_ID_SINGLE)
        elif c == _EOF:
            self.doctype_quirk()
        else:
            self.doctype_bogus()

    def s_between_pub_and_sys(self) -> None:
        c = self.consume()
        if c in _WS:
            pass
        elif c == ">":
            self.emit_doctype_pending()
            self.transition(_TS_DATA)
        elif c == '"':
            self.transition(_TS_DOCTYPE_SYSTEM_ID_DOUBLE)
        elif c == "'":
            self.transition(_TS_DOCTYPE_SYSTEM_ID_SINGLE)
        elif c == _EOF:
            self.doctype_quirk()
        else:  # 含 '['
            self.doctype_bogus()

    def s_after_doctype_system_keyword(self) -> None:
        c = self.consume()
        if c in _WS:
            self.transition(_TS_BEFORE_DOCTYPE_SYSTEM_ID)
        elif c == ">" or c == _EOF:
            self.doctype_quirk()
        elif c == '"':
            self.transition(_TS_DOCTYPE_SYSTEM_ID_DOUBLE)
        elif c == "'":
            self.transition(_TS_DOCTYPE_SYSTEM_ID_SINGLE)
        else:
            self.doctype_bogus()

    def s_before_doctype_system_id(self) -> None:
        c = self.consume()
        if c in _WS:
            pass
        elif c == '"':
            self.transition(_TS_DOCTYPE_SYSTEM_ID_DOUBLE)
        elif c == "'":
            self.transition(_TS_DOCTYPE_SYSTEM_ID_SINGLE)
        elif c == ">" or c == _EOF:
            self.doctype_quirk()
        else:
            self.doctype_bogus()

    def s_doctype_system_id_double(self) -> None:
        self.doctype_id(self.doctype_pending.sys_id, '"', _TS_AFTER_DOCTYPE_SYSTEM_ID)

    def s_doctype_system_id_single(self) -> None:
        self.doctype_id(self.doctype_pending.sys_id, "'", _TS_AFTER_DOCTYPE_SYSTEM_ID)

    def s_after_doctype_system_id(self) -> None:
        c = self.consume()
        if c in _WS:
            pass
        elif c == ">":
            self.emit_doctype_pending()
            self.transition(_TS_DATA)
        elif c == _EOF:
            self.doctype_quirk()
        else:  # 含 '['：不强制怪异模式
            self.unconsume()
            self.transition(_TS_BOGUS_DOCTYPE)

    def s_bogus_doctype(self) -> None:
        c = self.cur()
        if c == ">":
            self.advance()
            self.emit_doctype_pending()
            self.transition(_TS_DATA)
        elif c == _EOF:
            self.emit_doctype_pending()
            self.transition(_TS_DATA)
        else:
            self.advance()

    def s_cdata_section(self) -> None:
        buf = self.data_buffer
        buf.add(self.take(_RX_CDATA))
        if self.cur() == _NUL:
            buf.add(self.consume())
            return
        if self.match_consume("]]>") or self.is_empty():
            tok = _Token(_T_CHAR)
            tok.is_cdata = True
            tok.data.set(buf.s)
            tok.has_null = _NUL in buf.s
            self.emit_token(tok)
            self.transition(_TS_DATA)
        elif self.matches("]"):
            buf.add(self.consume())

    def doctype_id(self, buf: _Buf, quote: str, after: int) -> None:
        """DoctypePublicIdentifier_*、DoctypeSystemIdentifier_* 四个引号状态。"""
        c = self.consume()
        if c == quote:
            self.transition(after)
        elif c == _NUL:
            buf.add(_REPL)
        elif c == ">" or c == _EOF:
            self.doctype_quirk()
        else:
            buf.add(c)


_TS_HANDLERS: Final[dict[int, Callable[[_Tokenizer], None]]] = {
    _TS_DATA: _Tokenizer.s_data,
    _TS_DATA_WHITESPACE: _Tokenizer.s_data_whitespace,
    _TS_CHAR_REF_IN_DATA: _Tokenizer.s_char_ref_in_data,
    _TS_RCDATA: _Tokenizer.s_rcdata,
    _TS_CHAR_REF_IN_RCDATA: _Tokenizer.s_char_ref_in_rcdata,
    _TS_RAWTEXT: _Tokenizer.s_rawtext,
    _TS_SCRIPT_DATA: _Tokenizer.s_script_data,
    _TS_PLAINTEXT: _Tokenizer.s_plaintext,
    _TS_TAG_OPEN: _Tokenizer.s_tag_open,
    _TS_END_TAG_OPEN: _Tokenizer.s_end_tag_open,
    _TS_TAG_NAME: _Tokenizer.s_tag_name,
    _TS_RCDATA_LT: _Tokenizer.s_rcdata_lt,
    _TS_RCDATA_END_TAG_OPEN: _Tokenizer.s_rcdata_end_tag_open,
    _TS_RCDATA_END_TAG_NAME: _Tokenizer.s_rcdata_end_tag_name,
    _TS_RAWTEXT_LT: _Tokenizer.s_rawtext_lt,
    _TS_RAWTEXT_END_TAG_OPEN: _Tokenizer.s_rawtext_end_tag_open,
    _TS_RAWTEXT_END_TAG_NAME: _Tokenizer.s_rawtext_end_tag_name,
    _TS_SCRIPT_LT: _Tokenizer.s_script_lt,
    _TS_SCRIPT_END_TAG_OPEN: _Tokenizer.s_script_end_tag_open,
    _TS_SCRIPT_END_TAG_NAME: _Tokenizer.s_script_end_tag_name,
    _TS_SCRIPT_ESCAPE_START: _Tokenizer.s_script_escape_start,
    _TS_SCRIPT_ESCAPE_START_DASH: _Tokenizer.s_script_escape_start_dash,
    _TS_SCRIPT_ESCAPED: _Tokenizer.s_script_escaped,
    _TS_SCRIPT_ESCAPED_DASH: _Tokenizer.s_script_escaped_dash,
    _TS_SCRIPT_ESCAPED_DASH_DASH: _Tokenizer.s_script_escaped_dash_dash,
    _TS_SCRIPT_ESCAPED_LT: _Tokenizer.s_script_escaped_lt,
    _TS_SCRIPT_ESCAPED_END_TAG_OPEN: _Tokenizer.s_script_escaped_end_tag_open,
    _TS_SCRIPT_ESCAPED_END_TAG_NAME: _Tokenizer.s_script_escaped_end_tag_name,
    _TS_SCRIPT_DOUBLE_ESCAPE_START: _Tokenizer.s_script_double_escape_start,
    _TS_SCRIPT_DOUBLE_ESCAPED: _Tokenizer.s_script_double_escaped,
    _TS_SCRIPT_DOUBLE_ESCAPED_DASH: _Tokenizer.s_script_double_escaped_dash,
    _TS_SCRIPT_DOUBLE_ESCAPED_DASH_DASH: _Tokenizer.s_script_double_escaped_dash_dash,
    _TS_SCRIPT_DOUBLE_ESCAPED_LT: _Tokenizer.s_script_double_escaped_lt,
    _TS_SCRIPT_DOUBLE_ESCAPE_END: _Tokenizer.s_script_double_escape_end,
    _TS_BEFORE_ATTR_NAME: _Tokenizer.s_before_attr_name,
    _TS_ATTR_NAME: _Tokenizer.s_attr_name,
    _TS_AFTER_ATTR_NAME: _Tokenizer.s_after_attr_name,
    _TS_BEFORE_ATTR_VALUE: _Tokenizer.s_before_attr_value,
    _TS_ATTR_VALUE_DOUBLE: _Tokenizer.s_attr_value_double,
    _TS_ATTR_VALUE_SINGLE: _Tokenizer.s_attr_value_single,
    _TS_ATTR_VALUE_UNQUOTED: _Tokenizer.s_attr_value_unquoted,
    _TS_AFTER_ATTR_VALUE_QUOTED: _Tokenizer.s_after_attr_value_quoted,
    _TS_SELF_CLOSING: _Tokenizer.s_self_closing,
    _TS_BOGUS_COMMENT: _Tokenizer.s_bogus_comment,
    _TS_MARKUP_DECL_OPEN: _Tokenizer.s_markup_decl_open,
    _TS_PI_OPEN: _Tokenizer.s_pi_open,
    _TS_PI_TARGET: _Tokenizer.s_pi_target,
    _TS_AFTER_PI_TARGET: _Tokenizer.s_after_pi_target,
    _TS_PI_DATA: _Tokenizer.s_pi_data,
    _TS_PI_QUESTIONABLE: _Tokenizer.s_pi_questionable,
    _TS_COMMENT_START: _Tokenizer.s_comment_start,
    _TS_COMMENT_START_DASH: _Tokenizer.s_comment_start_dash,
    _TS_COMMENT: _Tokenizer.s_comment,
    _TS_COMMENT_END_DASH: _Tokenizer.s_comment_end_dash,
    _TS_COMMENT_END: _Tokenizer.s_comment_end,
    _TS_COMMENT_END_BANG: _Tokenizer.s_comment_end_bang,
    _TS_DOCTYPE: _Tokenizer.s_doctype,
    _TS_BEFORE_DOCTYPE_NAME: _Tokenizer.s_before_doctype_name,
    _TS_DOCTYPE_NAME: _Tokenizer.s_doctype_name,
    _TS_AFTER_DOCTYPE_NAME: _Tokenizer.s_after_doctype_name,
    _TS_AFTER_DOCTYPE_PUBLIC_KEYWORD: _Tokenizer.s_after_doctype_public_keyword,
    _TS_BEFORE_DOCTYPE_PUBLIC_ID: _Tokenizer.s_before_doctype_public_id,
    _TS_DOCTYPE_PUBLIC_ID_DOUBLE: _Tokenizer.s_doctype_public_id_double,
    _TS_DOCTYPE_PUBLIC_ID_SINGLE: _Tokenizer.s_doctype_public_id_single,
    _TS_AFTER_DOCTYPE_PUBLIC_ID: _Tokenizer.s_after_doctype_public_id,
    _TS_BETWEEN_PUB_AND_SYS: _Tokenizer.s_between_pub_and_sys,
    _TS_AFTER_DOCTYPE_SYSTEM_KEYWORD: _Tokenizer.s_after_doctype_system_keyword,
    _TS_BEFORE_DOCTYPE_SYSTEM_ID: _Tokenizer.s_before_doctype_system_id,
    _TS_DOCTYPE_SYSTEM_ID_DOUBLE: _Tokenizer.s_doctype_system_id_double,
    _TS_DOCTYPE_SYSTEM_ID_SINGLE: _Tokenizer.s_doctype_system_id_single,
    _TS_AFTER_DOCTYPE_SYSTEM_ID: _Tokenizer.s_after_doctype_system_id,
    _TS_BOGUS_DOCTYPE: _Tokenizer.s_bogus_doctype,
    _TS_CDATA_SECTION: _Tokenizer.s_cdata_section,
}


# ========== HtmlTreeBuilder ==========

(
    _ST_INITIAL,
    _ST_BEFORE_HTML,
    _ST_BEFORE_HEAD,
    _ST_IN_HEAD,
    _ST_AFTER_HEAD,
    _ST_IN_BODY,
    _ST_TEXT,
    _ST_IN_TABLE,
    _ST_IN_TABLE_TEXT,
    _ST_IN_CAPTION,
    _ST_IN_COLUMN_GROUP,
    _ST_IN_TABLE_BODY,
    _ST_IN_ROW,
    _ST_IN_CELL,
    _ST_IN_TEMPLATE,
    _ST_AFTER_BODY,
    _ST_IN_FRAMESET,
    _ST_AFTER_FRAMESET,
    _ST_AFTER_AFTER_BODY,
    _ST_AFTER_AFTER_FRAMESET,
    _ST_FOREIGN,
) = range(21)

_MAX_FORMATTING_ELEMENTS: Final = 512  # 含标记
_MAX_USED_FORMATTING_ELEMENTS: Final = 12
_MAX_DEPTH: Final = 512  # Parser 默认最大嵌套深度

_HEADINGS: Final = frozenset(("h1", "h2", "h3", "h4", "h5", "h6"))

# ForeignNames：SVG 标签与属性的大小写还原（键为小写）
_SVG_TAGS: Final = {
    s.lower(): s
    for s in (
        "altGlyph altGlyphDef altGlyphItem animateColor animateMotion animateTransform clipPath feBlend feColorMatrix "
        "feComponentTransfer feComposite feConvolveMatrix feDiffuseLighting feDisplacementMap feDistantLight "
        "feDropShadow feFlood feFuncA feFuncB feFuncG feFuncR feGaussianBlur feImage feMerge feMergeNode feMorphology "
        "feOffset fePointLight feSpecularLighting feSpotLight feTile feTurbulence foreignObject glyphRef "
        "linearGradient radialGradient textPath"
    ).split()
}
_SVG_ATTRS: Final = {
    s.lower(): s
    for s in (
        "attributeName attributeType baseFrequency baseProfile calcMode clipPathUnits diffuseConstant edgeMode "
        "filterUnits glyphRef gradientTransform gradientUnits kernelMatrix kernelUnitLength keyPoints keySplines "
        "keyTimes lengthAdjust limitingConeAngle markerHeight markerUnits markerWidth maskContentUnits maskUnits "
        "numOctaves pathLength patternContentUnits patternTransform patternUnits pointsAtX pointsAtY pointsAtZ "
        "preserveAlpha preserveAspectRatio primitiveUnits refX refY repeatCount repeatDur requiredExtensions "
        "requiredFeatures specularConstant specularExponent spreadMethod startOffset stdDeviation stitchTiles "
        "surfaceScale systemLanguage tableValues targetX targetY textLength viewBox viewTarget xChannelSelector "
        "yChannelSelector zoomAndPan"
    ).split()
}


def _foreign_tag_name(name: str, ns: str) -> str:
    lowered = _lower(name)
    if ns == _NS_SVG:
        return _SVG_TAGS.get(lowered, lowered)
    return lowered


def _foreign_attr_name(key: str, ns: str) -> str:
    lowered = _lower(key)
    if ns == _NS_SVG:
        return _SVG_ATTRS.get(lowered, lowered)
    if ns == _NS_MATH and lowered == "definitionurl":
        return "definitionURL"
    return lowered


def _text_state(norm: str, ns: str) -> int | None:
    if ns == _NS_HTML:
        if norm in _RCDATA_TAGS:
            return _TS_RCDATA
        if norm in _DATA_TAGS:
            return _TS_RAWTEXT
    elif ns == _NS_SVG and norm == "script":
        return _TS_RAWTEXT
    return None


def _same_attrs(a: list[_Attr], b: list[_Attr]) -> bool:
    if len(a) != len(b):
        return False
    return all(a.count(x) == b.count(x) for x in a)


def _is_mathml_text_integration(el: _Node) -> bool:
    return el.ns == _NS_MATH and el.norm in ("mi", "mn", "mo", "ms", "mtext")


def _is_html_integration(el: _Node) -> bool:
    if el.ns == _NS_MATH and el.norm == "annotation-xml":
        enc = _lower(el.attr_of("encoding"))
        if enc in ("text/html", "application/xhtml+xml"):
            return True
    return el.ns == _NS_SVG and el.name in ("desc", "foreignObject", "title")


def _child_element_count(n: _Node) -> int:
    return sum(1 for c in n.children if c.kind == _ELEMENT)


def _insert_adopted_at(n: _Node, parent: _Node, before: _Node | None) -> None:
    if n.parent is not None:
        n.detach()
    if n.parent is not None or (before is not None and before.parent is not parent):
        return
    if parent.kind == _DOCUMENT and _child_element_count(parent) != 0:
        return
    a: _Node | None = parent
    while a is not None:
        if a is n:
            return
        a = a.parent
    if before is None:
        parent.append_child(n)
    else:
        before.before(n)


def _find_body(root: _Node) -> _Node | None:
    """按文档顺序找第一个 body 元素。"""
    stack = [c for c in reversed(root.children) if c.kind == _ELEMENT]
    while stack:
        c = stack.pop()
        if c.norm == "body":
            return c
        stack.extend(x for x in reversed(c.children) if x.kind == _ELEMENT)
    return None


def _is_whitespace_token(t: _Token) -> bool:
    return t.typ == _T_CHAR and _is_blank(t.data.s)


def _merge_attributes(src: _Token, dest: _Node) -> None:
    """HtmlTreeBuilderState#mergeAttributes：html、body 重复开始标签的属性并入已有元素（用未规范化的原始属性名）。

    Attributes.put(Attribute) 以 getValue()（null 变为 ""）写入，无参数属性在这里变成 attr=""。
    """
    if not src.attr_list:
        return
    for key, val, _ in src.attrs:
        if len(dest.attrs) >= _MAX_ATTRIBUTES:
            break
        if not dest.has_attr(key):
            dest.attrs.append((key, val, True))


_BEFORE_HTML_TO_HEAD: Final = frozenset(("body", "br", "head", "html"))
_IN_HEAD_EMPTY: Final = frozenset(("base", "basefont", "bgsound", "link"))
_IN_HEAD_END: Final = frozenset(("body", "br", "html"))
_AFTER_HEAD_BODY: Final = frozenset(("body", "br", "html"))
_IN_BODY_START_TO_HEAD: Final = frozenset(
    "base basefont bgsound link meta noframes script style template title".split()
)
_IN_BODY_START_P_CLOSERS: Final = frozenset(
    (
        "address article aside blockquote center details dialog dir div dl fieldset figcaption figure footer header "
        "hgroup main menu nav ol p search section summary ul"
    ).split()
)
_LI_BREAKERS: Final = frozenset(("address", "div", "p"))
_DD_DT: Final = frozenset(("dd", "dt"))
_APPLETS: Final = frozenset(("applet", "marquee", "object"))
_MEDIA_TAGS: Final = frozenset(("param", "source", "track"))
_IN_BODY_START_DROP: Final = frozenset("caption col colgroup frame head tbody td tfoot th thead tr".split())
_IN_BODY_END_CLOSERS: Final = frozenset(
    (
        "address article aside blockquote button center details dialog dir div dl fieldset figcaption figure footer "
        "header hgroup listing main menu nav ol pre search section select summary ul"
    ).split()
)
_ADOPTION_FORMATTERS: Final = frozenset("a b big code em font i nobr s small strike strong tt u".split())
_FORMATTERS: Final = frozenset("b big code em font i s small strike strong tt u".split())
_EMPTY_IN_BODY: Final = frozenset(("area", "br", "embed", "img", "keygen", "wbr"))
_TABLE_TO_BODY: Final = frozenset(("tbody", "tfoot", "thead"))
_TABLE_ADD_BODY: Final = frozenset(("td", "th", "tr"))
_TABLE_TO_HEAD: Final = frozenset(("script", "style", "template"))
_CELL_NAMES: Final = frozenset(("td", "th"))
_CELL_BODY: Final = frozenset(("body", "caption", "col", "colgroup", "html"))
_CELL_TABLE: Final = frozenset(("table", "tbody", "tfoot", "thead", "tr"))
_CELL_COL: Final = frozenset("caption col colgroup tbody td tfoot th thead tr".split())
_TABLE_END_ERR: Final = frozenset("body caption col colgroup html tbody td tfoot th thead tr".split())
_TABLE_FOSTER: Final = frozenset(("table", "tbody", "tfoot", "thead", "tr"))
_TABLE_BODY_EXIT: Final = frozenset(("caption", "col", "colgroup", "tbody", "tfoot", "thead"))
_TABLE_BODY_END_IGNORE: Final = frozenset("body caption col colgroup html td th tr".split())
_ROW_MISSING: Final = frozenset("caption col colgroup tbody tfoot thead tr".split())
_ROW_IGNORE: Final = frozenset("body caption col colgroup html td th".split())
_TABLE_END_IGNORE: Final = frozenset(("tbody", "tfoot", "thead"))
_CAPTION_IGNORE: Final = frozenset("body col colgroup html tbody td tfoot th thead tr".split())
_TEMPLATE_TO_HEAD: Final = frozenset("base basefont bgsound link meta noframes script style template title".split())
_TEMPLATE_TO_TABLE: Final = frozenset(("caption", "colgroup", "tbody", "tfoot", "thead"))
_FOREIGN_TO_HTML: Final = frozenset(
    (
        "b big blockquote body br center code dd div dl dt em embed h1 h2 h3 h4 h5 h6 head hr i img li listing menu "
        "meta nobr ol p pre ruby s small span strike strong sub sup table tt u ul var"
    ).split()
)


class _Noscript:
    __slots__ = ("boundary", "saved_form")

    def __init__(self, boundary: _Node, saved_form: _Node | None) -> None:
        self.boundary = boundary
        self.saved_form = saved_form


class _Builder:
    __slots__ = (
        "context_el",
        "doc",
        "form_el",
        "formatting",
        "foster_inserts",
        "frag_root",
        "fragment_parsing",
        "frameset_ok",
        "head_el",
        "noscript",
        "orig_state",
        "pending",
        "seen",
        "stack",
        "state",
        "tk",
        "tmpl_modes",
    )

    def __init__(self, inp: str) -> None:
        self.doc = _Node(_DOCUMENT)
        self.stack: list[_Node] = []
        self.state = _ST_INITIAL
        self.orig_state = _ST_INITIAL
        self.head_el: _Node | None = None
        self.form_el: _Node | None = None
        self.context_el: _Node | None = None
        self.frag_root: _Node | None = None
        self.formatting: list[_Node | None] = []  # None 为作用域标记
        self.tmpl_modes: list[int] = []
        self.noscript: _Noscript | None = None
        self.pending: list[_Token] = []  # 表格里暂存的字符令牌
        self.frameset_ok = True
        self.foster_inserts = False
        self.fragment_parsing = False
        self.seen: set[str] = set()  # 见过自闭合写法的外来标签
        self.tk = _Tokenizer(inp, self)

    def run(self) -> None:
        tk = self.tk
        while True:
            tok = self.read_token()
            self.process(tok)
            if tok is tk.char_pending:
                tok.reset_char()
            if tok.typ == _T_EOF:
                return

    def read_token(self) -> _Token:
        """HtmlTreeBuilder#readToken：在逐字符处理空白的插入模式里，先把前导空白单独读出来。"""
        if (
            self.noscript is None
            and self.state in _WHITESPACE_MODES
            and self.use_current_or_foreign_insert(self.tk.char_pending)
        ):
            return self.tk.read_whitespace()
        return self.tk.read()

    def process(self, t: _Token) -> bool:
        if self.noscript is not None and self.state != _ST_TEXT:
            return self.process_noscript_token(t)
        if self.use_current_or_foreign_insert(t):
            return _ST_HANDLERS[self.state](self, t)
        return self.s_foreign(t)

    def process_state(self, st: int, t: _Token) -> bool:
        return _ST_HANDLERS[st](self, t)

    def transition(self, s: int) -> None:
        self.state = s

    def mark_insertion_mode(self) -> None:
        self.orig_state = self.state

    def process_start_tag(self, name: str) -> bool:
        return self.process(_start_token(name))

    def process_end_tag(self, name: str) -> bool:
        return self.process(_end_token(name))

    # ----- 栈 -----

    def has_current_element(self) -> bool:
        return len(self.stack) > 0

    def current_element(self) -> _Node:
        return self.stack[-1]

    def current_el_or_doc(self) -> _Node:
        return self.stack[-1] if self.stack else self.doc

    def push(self, el: _Node) -> None:
        self.stack.append(el)

    def pop(self) -> _Node:
        return self.stack.pop()

    def current_element_is(self, name: str) -> bool:
        return self.current_element_is_ns(name, _NS_HTML)

    def current_element_is_ns(self, name: str, ns: str) -> bool:
        if not self.stack:
            return False
        c = self.stack[-1]
        return c.norm == name and c.ns == ns

    def adjusted_current_element(self) -> _Node:
        if self.fragment_parsing and len(self.stack) == 1 and self.context_el is not None:
            return self.context_el
        return self.stack[-1]

    def current_el_ns(self) -> str:
        return self.adjusted_current_element().ns

    def get_from_stack(self, name: str) -> _Node | None:
        for el in reversed(self.stack):
            if el.ns == _NS_HTML and el.norm == name:
                return el
        return None

    def on_stack(self, name: str) -> bool:
        return self.get_from_stack(name) is not None

    def on_stack_el(self, el: _Node) -> bool:
        return any(n is el for n in self.stack)

    def remove_from_stack(self, el: _Node) -> bool:
        stack = self.stack
        for i in range(len(stack) - 1, -1, -1):
            if stack[i] is el:
                del stack[i]
                return True
        return False

    def pop_stack_to_close(self, name: str) -> _Node | None:
        for _ in range(len(self.stack)):
            el = self.pop()
            if el.ns == _NS_HTML and el.norm == name:
                return el
        return None

    def pop_stack_to_close_any_namespace(self, name: str) -> None:
        for _ in range(len(self.stack)):
            if self.pop().norm == name:
                return

    def pop_stack_to_close_set(self, names: frozenset[str]) -> None:
        for _ in range(len(self.stack)):
            el = self.pop()
            if el.ns == _NS_HTML and el.norm in names:
                break

    def clear_stack_to_context(self, names: tuple[str, ...]) -> None:
        for i in range(len(self.stack) - 1, -1, -1):
            nxt = self.stack[i]
            if nxt.ns == _NS_HTML and (nxt.norm == "html" or nxt.norm in names):
                break
            self.pop()

    def clear_stack_to_table_context(self) -> None:
        self.clear_stack_to_context(("table", "template"))

    def clear_stack_to_table_body_context(self) -> None:
        self.clear_stack_to_context(("tbody", "tfoot", "thead", "template"))

    def clear_stack_to_table_row_context(self) -> None:
        self.clear_stack_to_context(("tr", "template"))

    def insert_on_stack_after(self, after: _Node, el: _Node) -> None:
        stack = self.stack
        for j in range(len(stack) - 1, -1, -1):
            if stack[j] is after:
                stack.insert(j + 1, el)
                return
        stack.append(el)

    # ----- 作用域 -----

    def in_specific_scope(self, target: str, boundary: int) -> bool:
        for el in reversed(self.stack):
            if el.ns == _NS_HTML and el.norm == target:
                return True
            if el.opts & boundary:
                return False
        return False

    def has_heading_in_scope(self) -> bool:
        for el in reversed(self.stack):
            if el.ns == _NS_HTML and el.norm in _HEADINGS:
                return True
            if el.opts & _OPT_SCOPE:
                return False
        return False

    def in_scope(self, name: str) -> bool:
        return self.in_specific_scope(name, _OPT_SCOPE)

    def in_scope_el(self, target: _Node) -> bool:
        for el in reversed(self.stack):
            if el is target:
                return True
            if el.opts & _OPT_SCOPE:
                return False
        return False

    def in_list_item_scope(self, name: str) -> bool:
        return self.in_specific_scope(name, _OPT_SCOPE | _OPT_LIST_SCOPE)

    def in_button_scope(self, name: str) -> bool:
        return self.in_specific_scope(name, _OPT_SCOPE | _OPT_BUTTON_SCOPE)

    def in_table_scope(self, name: str) -> bool:
        return self.in_specific_scope(name, _OPT_TABLE_SCOPE)

    # ----- 隐含结束标签 -----

    def generate_implied_end_tags_except(self, exclude: str) -> None:
        while self.stack and self.stack[-1].opts & _OPT_IMPLIED_END:
            if exclude != "" and self.current_element_is(exclude):
                break
            self.pop()

    def generate_implied_end_tags(self, thorough: bool = False) -> None:
        opt = _OPT_THOROUGH if thorough else _OPT_IMPLIED_END
        while self.stack and self.stack[-1].opts & opt:
            self.pop()

    def close_element(self, name: str) -> None:
        self.generate_implied_end_tags_except(name)
        self.pop_stack_to_close(name)

    # ----- 元素与节点的创建、插入 -----

    def create_element_for(self, start: _Token, ns: str) -> _Node:
        """HtmlTreeBuilder#createElementFor：规范化属性名并按首个胜出去重。"""
        if ns == _NS_HTML:
            name = norm = start.norm
        else:
            name, norm = start.name.s, start.norm
        attrs: list[_Attr] = []
        if start.attrs:
            seen_keys: set[str] = set()
            for key, val, has_val in start.attrs:
                key = _lower(key) if ns == _NS_HTML else _foreign_attr_name(key, ns)
                folded = _lower(key)
                if folded in seen_keys:
                    continue
                seen_keys.add(folded)
                attrs.append((key, val, has_val))
        return _element(name, norm, ns, attrs)

    def do_insert_element(self, el: _Node) -> None:
        # enforceStackDepthLimit：达到最大深度时先弹出最深的元素
        while len(self.stack) >= _MAX_DEPTH:
            trimmed = self.pop()
            self.on_stack_pruned_for_depth(trimmed)
        self.insert_node(el, self.current_el_or_doc())
        self.push(el)

    def on_stack_pruned_for_depth(self, el: _Node) -> None:
        if el is self.head_el:
            self.head_el = None
        if el is self.form_el:
            self.form_el = None
        self.remove_from_active_formatting_elements(el)
        if el.norm == "template":
            self.clear_formatting_elements_to_last_marker()
            if self.tmpl_modes:
                self.pop_template_mode()
            self.reset_insertion_mode()
        elif self.noscript is not None and el is self.noscript.boundary:
            self.restore_noscript_state()

    def mark_seen_self_close(self, el: _Node) -> None:
        if el.ns != _NS_HTML:
            self.seen.add(el.ns + ":" + el.name)

    def insert_element_for(self, start: _Token) -> _Node:
        el = self.create_element_for(start, _NS_HTML)
        self.do_insert_element(el)
        if start.self_closing:
            self.mark_seen_self_close(el)
        if el.norm in _VOID_TAGS:
            self.pop()
        return el

    def insert_foreign_element_for(self, start: _Token, ns: str) -> _Node:
        start.set_name(_foreign_tag_name(start.name.s, ns))
        el = self.create_element_for(start, ns)
        self.do_insert_element(el)
        if start.self_closing:
            self.mark_seen_self_close(el)
            self.pop()
        return el

    def insert_empty_element_for(self, start: _Token) -> _Node:
        el = self.create_element_for(start, _NS_HTML)
        self.do_insert_element(el)
        self.pop()
        return el

    def insert_form_element(self, start: _Token, on_stack: bool) -> _Node:
        el = self.create_element_for(start, _NS_HTML)
        if not self.is_parsing_template_contents():
            self.form_el = el
        self.do_insert_element(el)
        if not on_stack:
            self.pop()
        return el

    def insertion_target(self, target: _Node) -> _Node:
        """解析器内部的 html 根只用于树构建，片段内容属于 context 副本。"""
        if target is self.frag_root and self.context_el is not None:
            return self.context_el
        return target

    def insert_node(self, n: _Node, target: _Node) -> None:
        if self.foster_inserts and target.ns == _NS_HTML and target.norm in _TABLE_FOSTER:
            self.insert_in_foster_parent(n)
        else:
            self.insertion_target(target).append_child(n)

    def insert_in_foster_parent(self, n: _Node) -> None:
        stack = self.stack
        for pos in range(len(stack) - 1, -1, -1):
            el = stack[pos]
            if el.is_html_named("template"):
                el.append_child(n)
                return
            if el.is_html_named("table"):
                if el.parent is not None:
                    el.before(n)
                else:
                    self.insertion_target(stack[pos - 1]).append_child(n)
                return
        self.insertion_target(stack[0]).append_child(n)

    def insert_adopted(self, n: _Node, target: _Node) -> None:
        """把节点移到 adoption agency 的插入位置。"""
        if self.foster_inserts and target.ns == _NS_HTML and target.norm in _TABLE_FOSTER:
            stack = self.stack
            for pos in range(len(stack) - 1, -1, -1):
                el = stack[pos]
                if el.is_html_named("template"):
                    _insert_adopted_at(n, el, None)
                    return
                if el.is_html_named("table"):
                    if el.parent is not None:
                        _insert_adopted_at(n, el.parent, el)
                    else:
                        _insert_adopted_at(n, self.insertion_target(stack[pos - 1]), None)
                    return
            target = stack[0]
        _insert_adopted_at(n, self.insertion_target(target), None)

    def insert_comment_node(self, t: _Token, target: _Node | None = None) -> None:
        if t.is_pi:
            n = _Node(_PI, t.data.s)
            n.target = t.target.s
        else:
            n = _Node(_COMMENT, t.data.s)
        self.insertion_target(self.current_el_or_doc() if target is None else target).append_child(n)

    def insert_character_node(self, t: _Token, replace: bool = False) -> None:
        t.normalize_nulls(replace)
        if t.data.s == "":
            return
        target = self.current_el_or_doc()
        n = self.create_character_node(t, self.insertion_target(target))
        self.insert_node(n, target)

    def insert_character_to_element(self, t: _Token, el: _Node) -> None:
        target = self.insertion_target(el)
        target.append_child(self.create_character_node(t, target))

    @staticmethod
    def create_character_node(t: _Token, target: _Node) -> _Node:
        if t.is_cdata:
            return _Node(_CDATA, t.data.s)
        if target.is_data_tag():
            return _Node(_DATA, t.data.s)
        return _Node(_TEXT, t.data.s)

    # ----- 前景/外来内容分派 -----

    def use_current_or_foreign_insert(self, t: _Token) -> bool:
        if not self.stack:
            return True
        el = self.adjusted_current_element()
        if el.ns == _NS_HTML:
            return True
        if _is_mathml_text_integration(el):
            if t.typ == _T_START and t.norm != "mglyph" and t.norm != "malignmark":
                return True
            if t.typ == _T_CHAR:
                return True
        if el.ns == _NS_MATH and el.norm == "annotation-xml" and t.typ == _T_START and t.norm == "svg":
            return True
        if _is_html_integration(el) and t.typ in (_T_START, _T_CHAR):
            return True
        return t.typ == _T_EOF

    # ----- 重置插入模式 -----

    def reset_insertion_mode(self) -> bool:
        orig = self.state
        if not self.stack:
            self.transition(_ST_IN_BODY)
        for pos in range(len(self.stack) - 1, -1, -1):
            last = pos == 0
            node: _Node | None = self.stack[pos]
            if last and self.fragment_parsing:
                node = self.context_el
            name = node.norm if node is not None and node.ns == _NS_HTML else ""
            if name in ("td", "th"):
                if not last:
                    self.transition(_ST_IN_CELL)
                    return self.state != orig
            elif name == "tr":
                self.transition(_ST_IN_ROW)
                return self.state != orig
            elif name in ("tbody", "thead", "tfoot"):
                self.transition(_ST_IN_TABLE_BODY)
                return self.state != orig
            elif name == "caption":
                self.transition(_ST_IN_CAPTION)
                return self.state != orig
            elif name == "colgroup":
                self.transition(_ST_IN_COLUMN_GROUP)
                return self.state != orig
            elif name == "table":
                self.transition(_ST_IN_TABLE)
                return self.state != orig
            elif name == "template":
                self.transition(self.tmpl_modes[-1])
                return self.state != orig
            elif name == "head":
                if not last:
                    self.transition(_ST_IN_HEAD)
                    return self.state != orig
            elif name == "body":
                self.transition(_ST_IN_BODY)
                return self.state != orig
            elif name == "frameset":
                self.transition(_ST_IN_FRAMESET)
                return self.state != orig
            elif name == "html":
                self.transition(_ST_BEFORE_HEAD if self.head_el is None else _ST_AFTER_HEAD)
                return self.state != orig
            if last:
                self.transition(_ST_IN_BODY)
                break
        return self.state != orig

    def reset_body(self) -> None:
        """HtmlTreeBuilder#resetBody：AfterBody 之后又来内容时，把 body 放回栈并回到 InBody。"""
        if not self.on_stack("body"):
            body = _find_body(self.doc)
            if body is not None:
                self.push(body)
        self.transition(_ST_IN_BODY)

    def fragment_context_is(self, name: str) -> bool:
        return self.fragment_parsing and self.context_el is not None and self.context_el.is_html_named(name)

    def is_parsing_template_contents(self) -> bool:
        return self.on_stack("template") or self.fragment_context_is("template")

    # ----- 活动格式化元素 -----

    def add_formatting_element(self, pos: int, el: _Node | None) -> None:
        self.formatting.insert(pos, el)
        if len(self.formatting) > _MAX_FORMATTING_ELEMENTS:
            del self.formatting[0]

    def push_active_formatting_elements(self, el: _Node) -> None:
        self.check_active_formatting_elements(el)
        self.add_formatting_element(len(self.formatting), el)

    def insert_marker_to_formatting_elements(self) -> None:
        self.add_formatting_element(len(self.formatting), None)

    def index_in_formatting(self, el: _Node) -> int:
        for i, n in enumerate(self.formatting):
            if n is el:
                return i
        return -1

    def replace_formatting_element(self, out: _Node, new: _Node, bookmark: _Node) -> None:
        pos = self.index_in_formatting(bookmark)
        if pos == -1:
            self.remove_from_active_formatting_elements(out)
            self.add_formatting_element(len(self.formatting), new)
        elif bookmark is out:
            self.formatting[pos] = new
        else:
            self.remove_from_active_formatting_elements(out)
            self.add_formatting_element(self.index_in_formatting(bookmark) + 1, new)

    def check_active_formatting_elements(self, new: _Node) -> None:
        """Noah's Ark 子句：同名同属性的格式化元素最多留三个。"""
        num_seen = 0
        size = len(self.formatting) - 1
        ceil = max(size - _MAX_USED_FORMATTING_ELEMENTS, 0)
        for pos in range(size, ceil - 1, -1):
            el = self.formatting[pos]
            if el is None:
                break
            if new.norm == el.norm and _same_attrs(new.attrs, el.attrs):
                num_seen += 1
            if num_seen == 3:
                del self.formatting[pos]
                break

    @staticmethod
    def recreate_element(src: _Node) -> _Node:
        return _element(src.name, src.norm, src.ns, list(src.attrs))

    def reconstruct_formatting_elements(self) -> None:
        formatting = self.formatting
        if not formatting:
            return
        last = formatting[-1]
        if last is None or self.on_stack_el(last):
            return
        entry: _Node | None = last
        size = len(formatting)
        ceil = max(size - _MAX_USED_FORMATTING_ELEMENTS, 0)
        pos = size - 1
        skip = False
        while True:
            if pos == ceil:
                skip = True
                break
            pos -= 1
            entry = formatting[pos]
            if entry is None or self.on_stack_el(entry):
                break
        while True:
            if not skip:
                pos += 1
                entry = formatting[pos]
            skip = False
            assert entry is not None
            new_el = self.recreate_element(entry)
            self.do_insert_element(new_el)
            formatting[pos] = new_el
            if pos == size - 1:
                break

    def clear_formatting_elements_to_last_marker(self) -> None:
        while self.formatting:
            if self.formatting.pop() is None:
                break

    def remove_from_active_formatting_elements(self, el: _Node) -> None:
        formatting = self.formatting
        for pos in range(len(formatting) - 1, -1, -1):
            if formatting[pos] is el:
                del formatting[pos]
                break

    def is_in_active_formatting_elements(self, el: _Node) -> bool:
        return self.index_in_formatting(el) >= 0

    def get_active_formatting_element(self, name: str) -> _Node | None:
        for nxt in reversed(self.formatting):
            if nxt is None:
                break
            if nxt.norm == name:
                return nxt
        return None

    def replace_active_formatting_element(self, out: _Node, new: _Node) -> None:
        formatting = self.formatting
        for i in range(len(formatting) - 1, -1, -1):
            if formatting[i] is out:
                formatting[i] = new
                return

    # ----- 模板插入模式 -----

    def push_template_mode(self, s: int) -> None:
        self.tmpl_modes.append(s)

    def pop_template_mode(self) -> None:
        if self.tmpl_modes:
            self.tmpl_modes.pop()

    # ----- noscript：作为普通标记解析的「岛」 -----

    def start_noscript(self, start: _Token) -> None:
        boundary = self.insert_element_for(start)
        self.noscript = _Noscript(boundary, self.form_el)
        self.form_el = None

    def restore_noscript_state(self) -> None:
        assert self.noscript is not None
        self.form_el = self.noscript.saved_form
        self.noscript = None

    def in_noscript_scope(self, name: str) -> bool:
        if self.noscript is None:
            return False
        for el in reversed(self.stack):
            if el is self.noscript.boundary:
                return False
            if el.norm == name:
                return True
        return False

    def end_noscript(self) -> None:
        assert self.noscript is not None
        boundary = -1
        for pos in range(len(self.stack) - 1, -1, -1):
            if self.stack[pos] is self.noscript.boundary:
                boundary = pos
                break
        if boundary != -1:
            del self.stack[boundary:]
        self.restore_noscript_state()

    def process_noscript_token(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_START:
            return self.insert_noscript_start_tag(t)
        if typ == _T_END:
            return self.close_noscript_end_tag(t)
        if typ == _T_COMMENT:
            self.insert_comment_node(t)
            return True
        if typ == _T_CHAR:
            self.insert_character_node(t)
            if not _is_blank(t.data.s):
                self.frameset_ok = False
            return True
        if typ == _T_DOCTYPE:
            return False
        self.end_noscript()  # EOF
        return self.process(t)

    def insert_noscript_start_tag(self, start: _Token) -> bool:
        text_state = _text_state(start.norm, _NS_HTML)
        el = self.insert_element_for(start)
        if text_state is not None:
            if start.self_closing:
                if self.stack and self.stack[-1] is el:
                    self.pop()
            else:
                self.tk.transition(text_state)
                self.mark_insertion_mode()
                self.transition(_ST_TEXT)
        self.frameset_ok = False
        return True

    def close_noscript_end_tag(self, end: _Token) -> bool:
        assert self.noscript is not None
        name = end.norm
        if name == "noscript" and self.noscript.boundary is not self.frag_root:
            self.end_noscript()
            return True
        if not self.in_noscript_scope(name):
            return False
        self.pop_stack_to_close(name)
        return True

    def process_with_foster_inserts(self, t: _Token) -> None:
        """HtmlTreeBuilder#processWithFosterInserts：用 InBody 规则处理并开启 foster parenting。"""
        prev = self.foster_inserts
        self.foster_inserts = True
        self.s_in_body(t)
        self.foster_inserts = prev

    def handle_text_state(self, start: _Token, st: int | None) -> None:
        if st is not None:
            self.tk.transition(st)
        self.mark_insertion_mode()
        self.transition(_ST_TEXT)
        self.insert_element_for(start)

    # ========== HtmlTreeBuilderState ==========

    def s_initial(self, t: _Token) -> bool:
        if _is_whitespace_token(t):
            return True
        if t.typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif t.typ == _T_DOCTYPE:
            name = _lower(t.doc_name.s)
            n = _Node(_DOCTYPE)
            n.dt_name = name
            n.pub_sys = t.pub_sys
            n.public_id = t.pub_id.s
            n.system_id = t.sys_id.s
            self.doc.append_child(n)
            if t.force_quirks or name != "html" or _equal_fold(n.public_id, "HTML"):
                self.doc.quirks = True
            self.transition(_ST_BEFORE_HTML)
        else:
            self.doc.quirks = True
            self.transition(_ST_BEFORE_HTML)
            return self.process(t)
        return True

    def s_before_html(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_DOCTYPE:
            return False
        if typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif _is_whitespace_token(t):
            self.insert_character_node(t)  # 超出规范：保留空白
        elif typ == _T_START and t.norm == "html":
            self.insert_element_for(t)
            self.transition(_ST_BEFORE_HEAD)
        elif typ == _T_END and t.norm not in _BEFORE_HTML_TO_HEAD:
            return False
        else:
            self.process_start_tag("html")
            self.transition(_ST_BEFORE_HEAD)
            return self.process(t)
        return True

    def s_before_head(self, t: _Token) -> bool:
        typ = t.typ
        if _is_whitespace_token(t):
            self.insert_character_node(t)  # 超出规范：保留空白
        elif typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            return False
        elif typ == _T_START and t.norm == "html":
            return self.s_in_body(t)
        elif typ == _T_START and t.norm == "head":
            self.head_el = self.insert_element_for(t)
            self.transition(_ST_IN_HEAD)
        elif typ == _T_END and t.norm not in _BEFORE_HTML_TO_HEAD:
            return False
        else:
            self.process_start_tag("head")
            return self.process(t)
        return True

    def s_in_head(self, t: _Token) -> bool:
        if _is_whitespace_token(t):
            self.insert_character_node(t)  # 超出规范：保留空白
            return True
        typ = t.typ
        if typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            return False
        elif typ == _T_START:
            name = t.norm
            if name == "html":
                return self.s_in_body(t)
            if name in _IN_HEAD_EMPTY or name == "meta":
                self.insert_empty_element_for(t)
            elif name in ("title", "noframes", "style"):
                self.handle_text_state(t, _text_state(name, _NS_HTML))
            elif name == "noscript":
                self.start_noscript(t)
            elif name == "script":
                self.handle_text_state(t, _TS_SCRIPT_DATA)
            elif name == "head":
                return False
            elif name == "template":
                self.insert_element_for(t)
                self.insert_marker_to_formatting_elements()
                self.frameset_ok = False
                self.transition(_ST_IN_TEMPLATE)
                self.push_template_mode(_ST_IN_TEMPLATE)
            else:
                self.process_end_tag("head")
                return self.process(t)
        elif typ == _T_END:
            name = t.norm
            if name == "head":
                self.pop()
                self.transition(_ST_AFTER_HEAD)
            elif name in _IN_HEAD_END:
                self.process_end_tag("head")
                return self.process(t)
            elif name == "template":
                if self.on_stack(name):
                    self.generate_implied_end_tags(True)
                    self.pop_stack_to_close(name)
                    self.clear_formatting_elements_to_last_marker()
                    self.pop_template_mode()
                    self.reset_insertion_mode()
            else:
                return False
        else:
            self.process_end_tag("head")
            return self.process(t)
        return True

    def after_head_anything_else(self, t: _Token) -> bool:
        self.process_start_tag("body")
        self.frameset_ok = True
        return self.process(t)

    def s_after_head(self, t: _Token) -> bool:
        typ = t.typ
        if _is_whitespace_token(t):
            self.insert_character_node(t)
        elif typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            pass
        elif typ == _T_START:
            name = t.norm
            if name == "html":
                return self.s_in_body(t)
            if name == "body":
                self.insert_element_for(t)
                self.frameset_ok = False
                self.transition(_ST_IN_BODY)
            elif name == "frameset":
                self.insert_element_for(t)
                self.transition(_ST_IN_FRAMESET)
            elif name in _IN_BODY_START_TO_HEAD:
                head = self.head_el
                if head is not None:
                    self.push(head)
                self.s_in_head(t)
                if head is not None:
                    self.remove_from_stack(head)
            elif name == "head":
                return False
            else:
                self.after_head_anything_else(t)
        elif typ == _T_END:
            name = t.norm
            if name in _AFTER_HEAD_BODY:
                self.after_head_anything_else(t)
            elif name == "template":
                self.s_in_head(t)
            else:
                return False
        else:
            self.after_head_anything_else(t)
        return True

    def s_in_body(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_CHAR:
            t.normalize_nulls(False)
            if t.data.s == "":
                return True
            disable = self.frameset_ok and not _is_whitespace_token(t)
            self.reconstruct_formatting_elements()
            self.insert_character_node(t)
            if disable:
                self.frameset_ok = False
        elif typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            return False
        elif typ == _T_START:
            return self.in_body_start_tag(t)
        elif typ == _T_END:
            return self.in_body_end_tag(t)
        elif typ == _T_EOF and self.tmpl_modes:
            return self.s_in_template(t)
        return True

    def in_body_start_tag(self, t: _Token) -> bool:
        name = t.norm
        if name == "a":
            if self.get_active_formatting_element("a") is not None:
                self.process_end_tag("a")
                remaining = self.get_from_stack("a")
                if remaining is not None:
                    self.remove_from_active_formatting_elements(remaining)
                    self.remove_from_stack(remaining)
            self.reconstruct_formatting_elements()
            self.push_active_formatting_elements(self.insert_element_for(t))
        elif name == "span":
            self.reconstruct_formatting_elements()
            self.insert_element_for(t)
        elif name == "li":
            self.frameset_ok = False
            for i in range(len(self.stack) - 1, 0, -1):
                el = self.stack[i]
                if el.norm == "li":
                    self.process_end_tag("li")
                    break
                if el.opts & _OPT_SPECIAL and el.norm not in _LI_BREAKERS:
                    break
            if self.in_button_scope("p"):
                self.process_end_tag("p")
            self.insert_element_for(t)
        elif name == "html":
            if self.on_stack("template"):
                return False
            if self.stack:
                _merge_attributes(t, self.stack[0])
        elif name == "body":
            if len(self.stack) < 2 or not self.stack[1].is_html_named("body") or self.on_stack("template"):
                return False
            self.frameset_ok = False
            body = self.get_from_stack("body")
            if body is not None:
                _merge_attributes(t, body)
        elif name == "frameset":
            if len(self.stack) < 2 or not self.stack[1].is_html_named("body"):
                return False
            if not self.frameset_ok:
                return False
            second = self.stack[1]
            if second.parent is not None:
                second.detach()
            del self.stack[1:]
            self.insert_element_for(t)
            self.transition(_ST_IN_FRAMESET)
        elif name == "form":
            if self.form_el is not None and not self.is_parsing_template_contents():
                return False
            if self.in_button_scope("p"):
                self.close_element("p")
            self.insert_form_element(t, True)
        elif name == "plaintext":
            if self.in_button_scope("p"):
                self.process_end_tag("p")
            self.insert_element_for(t)
            self.tk.transition(_TS_PLAINTEXT)
        elif name == "button":
            if self.in_button_scope("button"):
                self.process_end_tag("button")
                self.process(t)
            else:
                self.reconstruct_formatting_elements()
                self.insert_element_for(t)
                self.frameset_ok = False
        elif name == "nobr":
            self.reconstruct_formatting_elements()
            if self.in_scope("nobr"):
                self.process_end_tag("nobr")
                self.reconstruct_formatting_elements()
            self.push_active_formatting_elements(self.insert_element_for(t))
        elif name == "table":
            if not self.doc.quirks and self.in_button_scope("p"):
                self.process_end_tag("p")
            self.insert_element_for(t)
            self.frameset_ok = False
            self.transition(_ST_IN_TABLE)
        elif name == "input":
            if self.fragment_context_is("select"):
                return False
            if self.in_scope("select"):
                self.pop_stack_to_close("select")
            self.reconstruct_formatting_elements()
            el = self.insert_empty_element_for(t)
            if not _equal_fold(el.attr_of("type"), "hidden"):
                self.frameset_ok = False
        elif name == "hr":
            if self.in_button_scope("p"):
                self.process_end_tag("p")
            if self.in_scope("select"):
                self.generate_implied_end_tags()
            self.insert_empty_element_for(t)
            self.frameset_ok = False
        elif name == "image":
            # Jsoup 用 getFromStack("svg") 只查 HTML 命名空间，SVG 里的 svg 查不到，所以总是改成 img
            return self.process(t.set_name("img"))
        elif name == "textarea":
            self.tk.ignore_leading_lf()
            self.frameset_ok = False
            self.handle_text_state(t, _text_state(name, _NS_HTML))
        elif name == "xmp":
            if self.in_button_scope("p"):
                self.process_end_tag("p")
            self.reconstruct_formatting_elements()
            self.frameset_ok = False
            self.handle_text_state(t, _text_state(name, _NS_HTML))
        elif name == "iframe":
            self.frameset_ok = False
            self.handle_text_state(t, _text_state(name, _NS_HTML))
        elif name == "noembed":
            self.handle_text_state(t, _text_state(name, _NS_HTML))
        elif name == "noscript":
            self.reconstruct_formatting_elements()
            self.start_noscript(t)
        elif name == "select":
            if self.fragment_context_is("select"):
                return False
            if self.in_scope("select"):
                self.pop_stack_to_close("select")
            else:
                self.reconstruct_formatting_elements()
                self.insert_element_for(t)
                self.frameset_ok = False
        elif name == "math":
            self.reconstruct_formatting_elements()
            self.insert_foreign_element_for(t, _NS_MATH)
        elif name == "svg":
            self.reconstruct_formatting_elements()
            self.insert_foreign_element_for(t, _NS_SVG)
        elif name in _HEADINGS:
            if self.in_button_scope("p"):
                self.process_end_tag("p")
            if self.stack and self.stack[-1].norm in _HEADINGS:
                self.pop()
            self.insert_element_for(t)
        elif name in ("pre", "listing"):
            if self.in_button_scope("p"):
                self.process_end_tag("p")
            self.insert_element_for(t)
            self.tk.ignore_leading_lf()
            self.frameset_ok = False
        elif name in _DD_DT:
            self.frameset_ok = False
            bottom = len(self.stack) - 1
            upper = bottom - 24 if bottom >= 24 else 0
            for i in range(bottom, upper - 1, -1):
                el = self.stack[i]
                if el.norm in _DD_DT:
                    self.process_end_tag(el.norm)
                    break
                if el.opts & _OPT_SPECIAL and el.norm not in _LI_BREAKERS:
                    break
            if self.in_button_scope("p"):
                self.process_end_tag("p")
            self.insert_element_for(t)
        elif name == "option":
            if self.in_scope("select"):
                self.generate_implied_end_tags_except("optgroup")
            elif self.current_element_is("option"):
                self.process_end_tag("option")
            self.reconstruct_formatting_elements()
            self.insert_element_for(t)
        elif name == "optgroup":
            if self.in_scope("select"):
                self.generate_implied_end_tags()
            elif self.current_element_is("option"):
                self.process_end_tag("option")
            self.reconstruct_formatting_elements()
            self.insert_element_for(t)
        elif name in ("rb", "rtc"):
            if self.in_scope("ruby"):
                self.generate_implied_end_tags()
            self.insert_element_for(t)
        elif name in ("rp", "rt"):
            if self.in_scope("ruby"):
                self.generate_implied_end_tags_except("rtc")
            self.insert_element_for(t)
        elif name in _EMPTY_IN_BODY:
            self.reconstruct_formatting_elements()
            self.insert_empty_element_for(t)
            self.frameset_ok = False
        elif name in _FORMATTERS:
            self.reconstruct_formatting_elements()
            self.push_active_formatting_elements(self.insert_element_for(t))
        elif name in _IN_BODY_START_TO_HEAD:
            return self.s_in_head(t)
        else:
            st = _text_state(name, _NS_HTML)
            if st is not None:
                self.handle_text_state(t, st)
            elif name in _IN_BODY_START_P_CLOSERS:
                if self.in_button_scope("p"):
                    self.process_end_tag("p")
                self.insert_element_for(t)
            elif name in _APPLETS:
                self.reconstruct_formatting_elements()
                self.insert_element_for(t)
                self.insert_marker_to_formatting_elements()
                self.frameset_ok = False
            elif name in _MEDIA_TAGS:
                self.insert_empty_element_for(t)
            elif name in _IN_BODY_START_DROP:
                return False
            else:
                self.reconstruct_formatting_elements()
                self.insert_element_for(t)
        return True

    def in_body_end_tag(self, t: _Token) -> bool:
        name = t.norm
        if name == "template":
            self.s_in_head(t)
        elif name in ("sarcasm", "span"):
            return self.any_other_end_tag(t)
        elif name == "li":
            if not self.in_list_item_scope(name):
                return False
            self.generate_implied_end_tags_except(name)
            self.pop_stack_to_close(name)
        elif name == "body":
            if not self.in_scope("body"):
                return False
            self.transition(_ST_AFTER_BODY)
        elif name == "html":
            if not self.on_stack("body"):
                return False
            self.transition(_ST_AFTER_BODY)
            return self.process(t)
        elif name == "form":
            if not self.is_parsing_template_contents():
                current_form = self.form_el
                self.form_el = None
                if current_form is None or not self.in_scope(name):
                    return False
                self.generate_implied_end_tags()
                self.remove_from_stack(current_form)
            else:
                if not self.in_scope(name):
                    return False
                self.generate_implied_end_tags()
                self.pop_stack_to_close(name)
        elif name == "p":
            if not self.in_button_scope(name):
                self.process_start_tag(name)
                return self.process(t)
            self.generate_implied_end_tags_except(name)
            self.pop_stack_to_close(name)
        elif name in _DD_DT:
            if not self.in_scope(name):
                return False
            self.generate_implied_end_tags_except(name)
            self.pop_stack_to_close(name)
        elif name in _HEADINGS:
            if not self.has_heading_in_scope():
                return False
            self.generate_implied_end_tags_except(name)
            self.pop_stack_to_close_set(_HEADINGS)
        elif name == "br":
            self.process_start_tag("br")
            return False
        elif name in _ADOPTION_FORMATTERS:
            return self.in_body_end_tag_adoption(t)
        elif name in _IN_BODY_END_CLOSERS:
            if not self.in_scope(name):
                return False
            self.generate_implied_end_tags()
            self.pop_stack_to_close(name)
        elif name in _APPLETS:
            # Jsoup 这里写的是 inScope("name")（字面量），照搬
            if not self.in_scope("name"):
                if not self.in_scope(name):
                    return False
                self.generate_implied_end_tags()
                self.pop_stack_to_close(name)
                self.clear_formatting_elements_to_last_marker()
        else:
            return self.any_other_end_tag(t)
        return True

    def any_other_end_tag(self, t: _Token) -> bool:
        name = t.norm
        if self.get_from_stack(name) is None:
            return False
        for node in reversed(self.stack):
            if node.norm == name:
                self.generate_implied_end_tags_except(name)
                self.pop_stack_to_close(name)
                break
            if node.opts & _OPT_SPECIAL:
                return False
        return True

    def in_body_end_tag_adoption(self, t: _Token) -> bool:
        """adoption agency 算法（Jsoup 的实现，外层最多 8 轮）。"""
        subject = t.norm
        if self.current_element_is(subject) and not self.is_in_active_formatting_elements(self.current_element()):
            self.pop()
            return True
        for _ in range(8):
            format_el = self.get_active_formatting_element(subject)
            if format_el is None:
                return self.any_other_end_tag(t)
            stack = self.stack
            format_pos = -1
            for i in range(len(stack) - 1, -1, -1):
                if stack[i] is format_el:
                    format_pos = i
                    break
            if format_pos == -1:
                self.remove_from_active_formatting_elements(format_el)
                return True
            if not self.in_scope_el(format_el):
                return False
            furthest: _Node | None = None
            block_pos = format_pos + 1
            while block_pos < len(stack):
                if stack[block_pos].opts & _OPT_SPECIAL:
                    furthest = stack[block_pos]
                    break
                block_pos += 1
            if furthest is None:
                while self.current_element() is not format_el:
                    self.pop()
                self.pop()
                self.remove_from_active_formatting_elements(format_el)
                return True
            if format_pos == 0:
                return True
            common_ancestor = stack[format_pos - 1]
            bookmark = format_el
            last_node = furthest
            inner = 0
            node_pos = block_pos - 1
            while True:
                inner += 1
                if node_pos < 0 or node_pos >= len(stack):
                    return True
                node = stack[node_pos]
                if node is format_el:
                    break
                if inner > 3:
                    self.remove_from_active_formatting_elements(node)
                if not self.is_in_active_formatting_elements(node):
                    self.remove_from_stack(node)
                    node_pos -= 1
                    continue
                replacement = self.recreate_element(node)
                self.replace_active_formatting_element(node, replacement)
                stack[node_pos] = replacement
                node = replacement
                if last_node is furthest:
                    bookmark = node
                node.append_child(last_node)
                last_node = node
                node_pos -= 1
            self.insert_adopted(last_node, common_ancestor)
            replacement = self.recreate_element(format_el)
            replacement.append_children(furthest.children)
            furthest.append_child(replacement)
            self.replace_formatting_element(format_el, replacement, bookmark)
            self.remove_from_stack(format_el)
            self.insert_on_stack_after(furthest, replacement)
        return True

    def s_text(self, t: _Token) -> bool:
        if t.typ == _T_CHAR:
            self.insert_character_node(t)
        elif t.typ == _T_EOF:
            self.pop()
            self.transition(self.orig_state)
            if self.state == _ST_TEXT:
                self.transition(_ST_IN_BODY)
            return self.process(t)
        elif t.typ == _T_END:
            self.pop()
            self.transition(self.orig_state)
        return True

    def table_anything_else(self, t: _Token) -> bool:
        self.process_with_foster_inserts(t)
        return True

    def s_in_table(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_CHAR and self.stack and self.stack[-1].norm in _TABLE_FOSTER:
            self.pending = []
            self.mark_insertion_mode()
            self.transition(_ST_IN_TABLE_TEXT)
            return self.process(t)
        if typ == _T_COMMENT:
            self.insert_comment_node(t)
            return True
        if typ == _T_DOCTYPE:
            return False
        if typ == _T_START:
            name = t.norm
            if name == "caption":
                self.clear_stack_to_table_context()
                self.insert_marker_to_formatting_elements()
                self.insert_element_for(t)
                self.transition(_ST_IN_CAPTION)
            elif name == "colgroup":
                self.clear_stack_to_table_context()
                self.insert_element_for(t)
                self.transition(_ST_IN_COLUMN_GROUP)
            elif name == "col":
                self.clear_stack_to_table_context()
                self.process_start_tag("colgroup")
                return self.process(t)
            elif name in _TABLE_TO_BODY:
                self.clear_stack_to_table_context()
                self.insert_element_for(t)
                self.transition(_ST_IN_TABLE_BODY)
            elif name in _TABLE_ADD_BODY:
                self.clear_stack_to_table_context()
                self.process_start_tag("tbody")
                return self.process(t)
            elif name == "table":
                if not self.in_table_scope(name):
                    return False
                self.pop_stack_to_close(name)
                if not self.reset_insertion_mode():
                    self.insert_element_for(t)
                    return True
                return self.process(t)
            elif name in _TABLE_TO_HEAD:
                return self.s_in_head(t)
            elif name == "noscript":
                self.start_noscript(t)
            elif name == "input":
                if not (t.attr_list and _equal_fold(t.attr_get("type"), "hidden")):
                    return self.table_anything_else(t)
                self.insert_empty_element_for(t)
            elif name == "form":
                if self.form_el is not None and not self.is_parsing_template_contents():
                    return False
                self.insert_form_element(t, False)
            else:
                return self.table_anything_else(t)
            return True
        if typ == _T_END:
            name = t.norm
            if name == "table":
                if not self.in_table_scope(name):
                    return False
                self.pop_stack_to_close("table")
                self.reset_insertion_mode()
            elif name in _TABLE_END_ERR:
                return False
            elif name == "template":
                self.s_in_head(t)
            else:
                return self.table_anything_else(t)
            return True
        if typ == _T_EOF:
            return self.s_in_body(t)
        return self.table_anything_else(t)

    def s_in_table_text(self, t: _Token) -> bool:
        if t.typ == _T_CHAR:
            t.normalize_nulls(False)
            if t.data.s != "":
                cp = _Token(_T_CHAR)
                cp.has_null = t.has_null
                cp.is_cdata = t.is_cdata
                cp.data.set(t.data.s)
                self.pending.append(cp)
            return True
        if self.pending:
            for c in self.pending:
                if not _is_whitespace_token(c):
                    self.process_with_foster_inserts(c)
                else:
                    self.insert_character_node(c)
            self.pending = []
        self.transition(self.orig_state)
        return self.process(t)

    def s_in_caption(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_END and t.norm == "caption":
            if not self.in_table_scope("caption"):
                return False
            self.generate_implied_end_tags()
            self.pop_stack_to_close("caption")
            self.clear_formatting_elements_to_last_marker()
            self.transition(_ST_IN_TABLE)
        elif (typ == _T_START and t.norm in _CELL_COL) or (typ == _T_END and t.norm == "table"):
            if not self.in_table_scope("caption"):
                return False
            self.generate_implied_end_tags()
            self.pop_stack_to_close("caption")
            self.clear_formatting_elements_to_last_marker()
            self.transition(_ST_IN_TABLE)
            self.s_in_table(t)
        elif typ == _T_END and t.norm in _CAPTION_IGNORE:
            return False
        else:
            return self.s_in_body(t)
        return True

    def column_group_anything_else(self, t: _Token) -> bool:
        if not self.current_element_is("colgroup"):
            return False
        self.pop()
        self.transition(_ST_IN_TABLE)
        self.process(t)
        return True

    def s_in_column_group(self, t: _Token) -> bool:
        if _is_whitespace_token(t):
            self.insert_character_node(t)
            return True
        typ = t.typ
        if typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            pass
        elif typ == _T_START:
            if t.norm == "html":
                return self.s_in_body(t)
            if t.norm == "col":
                self.insert_empty_element_for(t)
            elif t.norm == "template":
                self.s_in_head(t)
            else:
                return self.column_group_anything_else(t)
        elif typ == _T_END:
            if t.norm == "colgroup":
                if not self.current_element_is("colgroup"):
                    return False
                self.pop()
                self.transition(_ST_IN_TABLE)
            elif t.norm == "col":
                return False
            elif t.norm == "template":
                self.s_in_head(t)
            else:
                return self.column_group_anything_else(t)
        elif typ == _T_EOF:
            return self.s_in_body(t)
        else:
            return self.column_group_anything_else(t)
        return True

    def exit_table_body(self, t: _Token) -> bool:
        if not (self.in_table_scope("tbody") or self.in_table_scope("thead") or self.in_table_scope("tfoot")):
            return False
        self.clear_stack_to_table_body_context()
        self.process_end_tag(self.current_element().norm)
        return self.process(t)

    def s_in_table_body(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_START:
            name = t.norm
            if name == "tr":
                self.clear_stack_to_table_body_context()
                self.insert_element_for(t)
                self.transition(_ST_IN_ROW)
            elif name in _CELL_NAMES:
                self.process_start_tag("tr")
                return self.process(t)
            elif name in _TABLE_BODY_EXIT:
                return self.exit_table_body(t)
            else:
                return self.s_in_table(t)
        elif typ == _T_END:
            name = t.norm
            if name in _TABLE_END_IGNORE:
                if not self.in_table_scope(name):
                    return False
                self.clear_stack_to_table_body_context()
                self.pop()
                self.transition(_ST_IN_TABLE)
            elif name == "table":
                return self.exit_table_body(t)
            elif name in _TABLE_BODY_END_IGNORE:
                return False
            else:
                return self.s_in_table(t)
        else:
            return self.s_in_table(t)
        return True

    def s_in_row(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_START:
            name = t.norm
            if name in _CELL_NAMES:
                self.clear_stack_to_table_row_context()
                self.insert_element_for(t)
                self.transition(_ST_IN_CELL)
                self.insert_marker_to_formatting_elements()
            elif name in _ROW_MISSING:
                if not self.in_table_scope("tr"):
                    return False
                self.clear_stack_to_table_row_context()
                self.pop()
                self.transition(_ST_IN_TABLE_BODY)
                return self.process(t)
            else:
                return self.s_in_table(t)
        elif typ == _T_END:
            name = t.norm
            if name == "tr":
                if not self.in_table_scope(name):
                    return False
                self.clear_stack_to_table_row_context()
                self.pop()
                self.transition(_ST_IN_TABLE_BODY)
            elif name == "table":
                if not self.in_table_scope("tr"):
                    return False
                self.clear_stack_to_table_row_context()
                self.pop()
                self.transition(_ST_IN_TABLE_BODY)
                return self.process(t)
            elif name in _TABLE_TO_BODY:
                if not self.in_table_scope(name):
                    return False
                if not self.in_table_scope("tr"):
                    return False
                self.clear_stack_to_table_row_context()
                self.pop()
                self.transition(_ST_IN_TABLE_BODY)
                return self.process(t)
            elif name in _ROW_IGNORE:
                return False
            else:
                return self.s_in_table(t)
        else:
            return self.s_in_table(t)
        return True

    def close_cell(self) -> None:
        if self.in_table_scope("td"):
            self.process_end_tag("td")
        else:
            self.process_end_tag("th")

    def s_in_cell(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_END:
            name = t.norm
            if name in _CELL_NAMES:
                if not self.in_table_scope(name):
                    self.transition(_ST_IN_ROW)
                    return False
                self.generate_implied_end_tags()
                self.pop_stack_to_close(name)
                self.clear_formatting_elements_to_last_marker()
                self.transition(_ST_IN_ROW)
            elif name in _CELL_BODY:
                return False
            elif name in _CELL_TABLE:
                if not self.in_table_scope(name):
                    return False
                self.close_cell()
                return self.process(t)
            else:
                return self.s_in_body(t)
        elif typ == _T_START and t.norm in _CELL_COL:
            if not (self.in_table_scope("td") or self.in_table_scope("th")):
                return False
            self.close_cell()
            return self.process(t)
        else:
            return self.s_in_body(t)
        return True

    def switch_template_mode(self, mode: int, t: _Token) -> bool:
        self.pop_template_mode()
        self.push_template_mode(mode)
        self.transition(mode)
        return self.process(t)

    def s_in_template(self, t: _Token) -> bool:
        typ = t.typ
        if typ in (_T_CHAR, _T_COMMENT, _T_DOCTYPE):
            self.s_in_body(t)
        elif typ == _T_START:
            name = t.norm
            if name in _TEMPLATE_TO_HEAD:
                self.s_in_head(t)
            elif name in _TEMPLATE_TO_TABLE:
                return self.switch_template_mode(_ST_IN_TABLE, t)
            elif name == "col":
                return self.switch_template_mode(_ST_IN_COLUMN_GROUP, t)
            elif name == "tr":
                return self.switch_template_mode(_ST_IN_TABLE_BODY, t)
            elif name in ("td", "th"):
                return self.switch_template_mode(_ST_IN_ROW, t)
            else:
                return self.switch_template_mode(_ST_IN_BODY, t)
        elif typ == _T_END:
            if t.norm != "template":
                return False
            self.s_in_head(t)
        elif typ == _T_EOF:
            if not self.on_stack("template"):
                return True
            while self.on_stack("template"):
                self.pop_stack_to_close("template")
                self.clear_formatting_elements_to_last_marker()
                self.pop_template_mode()
                self.reset_insertion_mode()
            return self.process(t)
        return True

    def s_after_body(self, t: _Token) -> bool:
        html = self.get_from_stack("html")
        typ = t.typ
        if _is_whitespace_token(t):
            # 超出规范：body 还在栈上，但空白要放到 html 节点里（即 </body> 之后）
            if html is not None:
                self.insert_character_to_element(t, html)
            else:
                self.s_in_body(t)
        elif typ == _T_COMMENT:
            self.insert_comment_node(t, html)
        elif typ == _T_DOCTYPE:
            return False
        elif typ == _T_START and t.norm == "html":
            return self.s_in_body(t)
        elif typ == _T_END and t.norm == "html":
            if self.fragment_parsing:
                return False
            self.transition(_ST_AFTER_AFTER_BODY)
        elif typ == _T_EOF:
            pass
        else:
            self.reset_body()
            return self.process(t)
        return True

    def process_frameset_characters(self, t: _Token) -> None:
        data = t.data.s
        if _is_blank(data):
            self.insert_character_node(t)
            return
        ws = "".join(c for c in data if c in _WS)
        if ws:
            t.data.set(ws)
            t.has_null = False
            self.insert_character_node(t)

    def s_in_frameset(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_CHAR:
            self.process_frameset_characters(t)
        elif typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            return False
        elif typ == _T_START:
            name = t.norm
            if name == "html":
                return self.s_in_body(t)
            if name == "frameset":
                self.insert_element_for(t)
            elif name == "frame":
                self.insert_empty_element_for(t)
            elif name == "noframes":
                return self.s_in_head(t)
            else:
                return False
        elif typ == _T_END and t.norm == "frameset":
            if not self.current_element_is("frameset"):
                return False
            self.pop()
            if not self.fragment_parsing and not self.current_element_is("frameset"):
                self.transition(_ST_AFTER_FRAMESET)
        elif typ == _T_EOF:
            pass
        else:
            return False
        return True

    def s_after_frameset(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_CHAR:
            self.process_frameset_characters(t)
        elif typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            return False
        elif typ == _T_START and t.norm == "html":
            return self.s_in_body(t)
        elif typ == _T_END and t.norm == "html":
            self.transition(_ST_AFTER_AFTER_FRAMESET)
        elif typ == _T_START and t.norm == "noframes":
            return self.s_in_head(t)
        elif typ == _T_EOF:
            pass
        else:
            return False
        return True

    def s_after_after_body(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_COMMENT:
            self.insert_comment_node(t, self.doc)
        elif typ == _T_DOCTYPE or (typ == _T_START and t.norm == "html"):
            return self.s_in_body(t)
        elif _is_whitespace_token(t):
            # 超出规范：body 和 html 还在栈上，但空白放到 </html> 之后（文档层）
            self.insert_character_to_element(t, self.doc)
        elif typ == _T_EOF:
            pass
        else:
            self.reset_body()
            return self.process(t)
        return True

    def s_after_after_frameset(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_COMMENT:
            self.insert_comment_node(t, self.doc)
        elif typ == _T_DOCTYPE or _is_whitespace_token(t) or (typ == _T_START and t.norm == "html"):
            return self.s_in_body(t)
        elif typ == _T_EOF:
            pass
        elif typ == _T_START and t.norm == "noframes":
            return self.s_in_head(t)
        else:
            return False
        return True

    def s_foreign(self, t: _Token) -> bool:
        typ = t.typ
        if typ == _T_CHAR:
            disable = self.frameset_ok and not _is_blank(t.data.s.replace(_NUL, ""))
            self.insert_character_node(t, True)
            if disable:
                self.frameset_ok = False
        elif typ == _T_COMMENT:
            self.insert_comment_node(t)
        elif typ == _T_DOCTYPE:
            pass
        elif typ == _T_START:
            if t.norm in _FOREIGN_TO_HTML:
                return self.breakout_to_html(t)
            if t.norm == "font" and (
                t.has_attr_ignore_case("color") or t.has_attr_ignore_case("face") or t.has_attr_ignore_case("size")
            ):
                return self.breakout_to_html(t)
            ns = self.current_el_ns()
            self.insert_foreign_element_for(t, ns)
            if ns == _NS_SVG and t.norm == "script":
                self.tk.transition(_TS_SCRIPT_DATA)
        elif typ == _T_END:
            if t.norm in ("br", "p"):
                return self.breakout_to_html(t)
            if t.norm == "script" and self.current_element_is_ns("script", _NS_SVG):
                self.pop()
                return True
            i = len(self.stack) - 1
            el = self.stack[i]
            while i != 0:
                if el.norm == t.norm:
                    self.pop_stack_to_close_any_namespace(el.norm)
                    return True
                i -= 1
                el = self.stack[i]
                if el.ns == _NS_HTML:
                    return self.process_state(self.state, t)
        return True

    def breakout_to_html(self, t: _Token) -> bool:
        while self.stack:
            cur = self.stack[-1]
            if cur.ns == _NS_HTML or _is_mathml_text_integration(cur) or _is_html_integration(cur):
                break
            self.pop()
        return self.process_state(self.state, t)


# 逐字符处理空白的插入模式（readToken 先把前导空白单独读出来）
_WHITESPACE_MODES: Final = frozenset(
    (
        _ST_INITIAL,
        _ST_BEFORE_HTML,
        _ST_BEFORE_HEAD,
        _ST_IN_HEAD,
        _ST_AFTER_HEAD,
        _ST_IN_COLUMN_GROUP,
        _ST_AFTER_BODY,
        _ST_AFTER_AFTER_BODY,
        _ST_AFTER_AFTER_FRAMESET,
    )
)

_ST_HANDLERS: Final[dict[int, Callable[[_Builder, _Token], bool]]] = {
    _ST_INITIAL: _Builder.s_initial,
    _ST_BEFORE_HTML: _Builder.s_before_html,
    _ST_BEFORE_HEAD: _Builder.s_before_head,
    _ST_IN_HEAD: _Builder.s_in_head,
    _ST_AFTER_HEAD: _Builder.s_after_head,
    _ST_IN_BODY: _Builder.s_in_body,
    _ST_TEXT: _Builder.s_text,
    _ST_IN_TABLE: _Builder.s_in_table,
    _ST_IN_TABLE_TEXT: _Builder.s_in_table_text,
    _ST_IN_CAPTION: _Builder.s_in_caption,
    _ST_IN_COLUMN_GROUP: _Builder.s_in_column_group,
    _ST_IN_TABLE_BODY: _Builder.s_in_table_body,
    _ST_IN_ROW: _Builder.s_in_row,
    _ST_IN_CELL: _Builder.s_in_cell,
    _ST_IN_TEMPLATE: _Builder.s_in_template,
    _ST_AFTER_BODY: _Builder.s_after_body,
    _ST_IN_FRAMESET: _Builder.s_in_frameset,
    _ST_AFTER_FRAMESET: _Builder.s_after_frameset,
    _ST_AFTER_AFTER_BODY: _Builder.s_after_after_body,
    _ST_AFTER_AFTER_FRAMESET: _Builder.s_after_after_frameset,
    _ST_FOREIGN: _Builder.s_foreign,
}


def _parse_document(inp: str) -> tuple[_Node, set[str]]:
    """Jsoup.parse(html)：返回 Document 与「见过自闭合」的外来标签集合。"""
    tb = _Builder(inp)
    tb.run()
    return tb.doc, tb.seen


def _parse_body_fragment(inp: str) -> tuple[_Node, set[str]]:
    """Jsoup.parseBodyFragment(html)：以 body 为上下文解析，返回装着结果的 body 副本。"""
    tb = _Builder(inp)
    tb.fragment_parsing = True
    context = _element("body", "body", _NS_HTML)
    tb.context_el = context
    tb.frag_root = _element("html", "html", _NS_HTML)
    tb.doc.append_child(context)
    tb.push(tb.frag_root)
    tb.reset_insertion_mode()
    tb.run()
    return context, tb.seen
