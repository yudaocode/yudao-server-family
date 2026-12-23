//! 取 XML 根元素的命名空间与本地名，对应 Tika 的 `XmlRootExtractor`。
//!
//! Java 用 JDK 内置的 Xerces 读到第一个起始标签就停止，序言或根标签里有致命错误时没有结果。这里按同样的
//! 条件手写序言与根标签的解析：不展开实体，不应用 `ATTLIST` 默认属性；UCS-4 与 EBCDIC 视为取不到根元素。

use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;

use regex::bytes::Regex;

use super::xml_chars::{NAME, NAME_START, PUBLIC_ID, flags};

const XML_NS: &str = "http://www.w3.org/XML/1998/namespace";
const XMLNS_NS: &str = "http://www.w3.org/2000/xmlns/";

/// Xerces 探测编码时一次读完的字符数：非法字节落在其中会立即失败。
const DETECTED_CHARS: usize = 5;

static DECLARED_ENCODING: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r#"(?-u)\A<\?xml[ \t\r\n]+version[ \t\r\n]*=[ \t\r\n]*(?:"[^"]*"|'[^']*')[ \t\r\n]+encoding[ \t\r\n]*=[ \t\r\n]*["']([A-Za-z][A-Za-z0-9._-]*)["']"#,
    )
    .expect("编码声明的正则应合法")
});

#[derive(Debug, PartialEq, Eq, Hash)]
pub(super) struct XmlName {
    pub(super) namespace: String,
    pub(super) local: String,
}

#[derive(Clone, Copy, PartialEq)]
enum Encoding {
    Utf8,
    Utf16Le,
    Utf16Be,
    /// 与 ASCII 兼容的其它编码。
    Ascii,
}

fn is_multi_byte(encoding: &str) -> bool {
    is_shift_jis(encoding)
        || matches!(
            encoding,
            "gbk" | "gb2312" | "gb18030" | "big5" | "euc-jp" | "euc-kr"
        )
}

fn is_shift_jis(encoding: &str) -> bool {
    matches!(
        encoding,
        "shift_jis" | "shift-jis" | "sjis" | "windows-31j" | "ms932"
    )
}

fn is_single_byte(encoding: &str) -> bool {
    ["iso-8859-", "iso8859-", "windows-125"]
        .iter()
        .any(|prefix| encoding.starts_with(prefix))
        || matches!(
            encoding,
            "us-ascii"
                | "ascii"
                | "latin1"
                | "iso-latin-1"
                | "l1"
                | "cp1252"
                | "cp1251"
                | "cp1250"
                | "koi8-r"
                | "koi8-u"
        )
}

/// 近似解码多字节编码：合法的双字节一律当作一个汉字（非 Shift_JIS 的 A1-A9 区是符号），其余高位字节为
/// U+FFFD。声明与常见的根元素名都是 ASCII，只有名字里夹杂的高位字节受影响。
fn decode_multi_byte(body: &[u8], encoding: &str) -> Vec<char> {
    let shift_jis = is_shift_jis(encoding);
    let mut chars = Vec::with_capacity(body.len());
    let mut bytes = body.iter().copied().peekable();
    while let Some(byte) = bytes.next() {
        if byte.is_ascii() {
            chars.push(byte.into());
            continue;
        }
        let lead = if shift_jis {
            matches!(byte, 0x81..=0x9f | 0xe0..=0xfc)
        } else {
            matches!(byte, 0x81..=0xfe)
        };
        let paired = lead
            && bytes
                .next_if(|next| matches!(next, 0x40..=0x7e | 0x80..=0xfe))
                .is_some();
        chars.push(match byte {
            _ if !paired => char::REPLACEMENT_CHARACTER,
            0xa1..=0xa9 if !shift_jis => '\u{2022}',
            _ => '\u{4e00}',
        });
    }
    chars
}

/// 没有根元素，或在它之前就有致命错误时为 `None`。
pub(super) fn extract_root_element(data: &[u8]) -> Option<XmlName> {
    let (mut encoding, body) = match data {
        [0, 0, 0, 0x3c, ..]
        | [0x3c, 0, 0, 0, ..]
        | [0, 0, 0x3c, 0, ..]
        | [0, 0x3c, 0, 0, ..]
        | [0, 0, 0xfe, 0xff, ..]
        | [0xff, 0xfe, 0, 0, ..]
        | [0x4c, 0x6f, 0xa7, 0x94, ..] => return None,
        [0xef, 0xbb, 0xbf, body @ ..] => (Encoding::Utf8, body),
        [0xfe, 0xff, body @ ..] => (Encoding::Utf16Be, body),
        [0xff, 0xfe, body @ ..] => (Encoding::Utf16Le, body),
        [0, 0x3c, 0, 0x3f, ..] => (Encoding::Utf16Be, data),
        [0x3c, 0, 0x3f, 0, ..] => (Encoding::Utf16Le, data),
        _ => (Encoding::Utf8, data),
    };
    let declared = (encoding == Encoding::Utf8)
        .then(|| DECLARED_ENCODING.captures(&body[..body.len().min(300)]))
        .flatten()
        .map(|captures| String::from_utf8_lossy(&captures[1]).to_ascii_lowercase());
    let declared = declared.as_deref();

    // 解码是惰性的：非法字节之前的内容照常解析
    let mut truncated = false;
    let mut chars = Vec::with_capacity(body.len());
    if let Some(declared) = declared.filter(|name| is_multi_byte(name)) {
        encoding = Encoding::Ascii;
        chars = decode_multi_byte(body, declared);
    } else if declared.is_some_and(is_single_byte) {
        encoding = Encoding::Ascii;
        chars.extend(body.iter().map(|byte| char::from(*byte)));
    } else if encoding == Encoding::Utf8 {
        // 声明的编码不是严格的 `UTF-8`（如 `utf8`）时，非法字节变成 U+FFFD
        let lenient = declared.is_some_and(|name| name != "utf-8");
        for chunk in body.utf8_chunks() {
            chars.extend(chunk.valid().chars());
            if chunk.invalid().is_empty() {
                continue;
            }
            if !lenient {
                truncated = true;
                break;
            }
            chars.extend(chunk.invalid().iter().map(|_| char::REPLACEMENT_CHARACTER));
        }
    } else {
        if body.len() % 2 == 1 {
            // 奇数个字节转换失败，Tika 把数据截半（取偶数）后重试
            return extract_root_element(&data[..data.len() / 4 * 2]);
        }
        let units = body.as_chunks::<2>().0.iter().map(|pair| {
            if encoding == Encoding::Utf16Le {
                u16::from_le_bytes(*pair)
            } else {
                u16::from_be_bytes(*pair)
            }
        });
        for unit in char::decode_utf16(units) {
            let Ok(c) = unit else {
                truncated = true;
                break;
            };
            chars.push(c);
        }
    }
    if truncated && chars.len() < DETECTED_CHARS {
        return None;
    }
    Scanner {
        chars,
        position: 0,
        encoding,
        has_doctype: false,
        external_dtd: false,
        entities: HashMap::new(),
        parameter_entities: HashMap::new(),
        version11: false,
        standalone: false,
    }
    .parse()
}

fn is_space(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\r' | '\n')
}

fn is_xml_char(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\r' | ' '..='\u{fffd}' | '\u{10000}'..)
}

struct Scanner {
    chars: Vec<char>,
    position: usize,
    encoding: Encoding,
    has_doctype: bool,
    /// `DOCTYPE` 带 `SYSTEM` 或 `PUBLIC`：未声明的实体不算致命错误。
    external_dtd: bool,
    /// 内部子集声明的通用实体，值为是否可以出现在属性值里（内部实体且不含 `<`）。
    entities: HashMap<String, bool>,
    /// 参数实体的替换文本。
    parameter_entities: HashMap<String, String>,
    version11: bool,
    standalone: bool,
}

struct Attribute {
    prefix: String,
    local: String,
    value: String,
}

fn ensure(condition: bool) -> Option<()> {
    condition.then_some(())
}

impl Scanner {
    fn peek(&self, offset: usize) -> Option<char> {
        self.chars.get(self.position + offset).copied()
    }

    /// 接下来是 `text` 时跳过它。
    fn eat(&mut self, text: &str) -> bool {
        let matched = self.starts_with(text);
        if matched {
            self.position += text.chars().count();
        }
        matched
    }

    fn starts_with(&self, text: &str) -> bool {
        text.chars()
            .enumerate()
            .all(|(index, c)| self.peek(index) == Some(c))
    }

    /// 跳过空白，返回是否有空白。
    fn skip_space(&mut self) -> bool {
        let start = self.position;
        while self.peek(0).is_some_and(is_space) {
            self.position += 1;
        }
        self.position > start
    }

    /// XML 1.0 按 Xerces 的 `XMLChar` 字符表，XML 1.1 按第 5 版的区间。
    fn is_name_start(&self, c: char) -> bool {
        if !self.version11 {
            return flags(c) & NAME_START != 0;
        }
        matches!(c, ':' | '_' | 'A'..='Z' | 'a'..='z' | '\u{c0}'..='\u{d6}' | '\u{d8}'..='\u{f6}'
            | '\u{f8}'..='\u{2ff}' | '\u{370}'..='\u{37d}' | '\u{37f}'..='\u{1fff}'
            | '\u{200c}'..='\u{200d}' | '\u{2070}'..='\u{218f}' | '\u{2c00}'..='\u{2fef}'
            | '\u{3001}'..='\u{d7ff}' | '\u{f900}'..='\u{fdcf}' | '\u{fdf0}'..='\u{fffd}'
            | '\u{10000}'..='\u{effff}')
    }

    fn is_name_char(&self, c: char) -> bool {
        if !self.version11 {
            return flags(c) & NAME != 0;
        }
        self.is_name_start(c)
            || matches!(c, '-' | '.' | '0'..='9' | '\u{b7}' | '\u{300}'..='\u{36f}'
                | '\u{203f}'..='\u{2040}')
    }

    fn name(&mut self) -> Option<String> {
        let start = self.position;
        ensure(self.peek(0).is_some_and(|c| self.is_name_start(c)))?;
        while self.peek(0).is_some_and(|c| self.is_name_char(c)) {
            self.position += 1;
        }
        Some(self.chars[start..self.position].iter().collect())
    }

    /// 带引号的字面量，内容的每个字符都要满足 `allowed`。
    fn quoted(&mut self, allowed: impl Fn(char) -> bool) -> Option<String> {
        let quote = self.peek(0).filter(|c| matches!(c, '"' | '\''));
        ensure(quote.is_some())?;
        self.position += 1;
        let mut text = String::new();
        while let Some(c) = self.peek(0) {
            if Some(c) == quote {
                self.position += 1;
                return Some(text);
            }
            ensure(allowed(c))?;
            text.push(c);
            self.position += 1;
        }
        None
    }

    fn parse(&mut self) -> Option<XmlName> {
        if self.starts_with("<?xml") && self.peek(5).is_some_and(is_space) {
            self.xml_declaration()?;
        }
        loop {
            self.skip_space();
            if self.eat("<?") {
                self.processing_instruction()?;
            } else if self.eat("<!--") {
                self.comment()?;
            } else if !self.has_doctype && self.eat("<!DOCTYPE") {
                self.doctype()?;
            } else {
                ensure(self.eat("<"))?;
                return self.start_tag();
            }
        }
    }

    /// 声明里的 `名称 = "值"`。
    fn pseudo_attribute(&mut self) -> Option<String> {
        self.skip_space();
        ensure(self.eat("="))?;
        self.skip_space();
        self.quoted(is_xml_char)
    }

    fn xml_declaration(&mut self) -> Option<()> {
        self.position += 5;
        self.skip_space();
        ensure(self.eat("version"))?;
        let version = self.pseudo_attribute()?;
        ensure(version == "1.0" || version == "1.1")?;
        self.version11 = version == "1.1";
        let mut spaced = self.skip_space();
        if spaced && self.eat("encoding") {
            let encoding = self.pseudo_attribute()?.to_lowercase();
            ensure(match self.encoding {
                Encoding::Utf16Le | Encoding::Utf16Be => matches!(
                    encoding.as_str(),
                    "utf-16" | "utf-16le" | "utf-16be" | "iso-10646-ucs-2" | "ucs-2"
                ),
                Encoding::Utf8 => matches!(encoding.as_str(), "utf-8" | "utf8"),
                Encoding::Ascii => true,
            })?;
            spaced = self.skip_space();
        }
        if spaced && self.eat("standalone") {
            let standalone = self.pseudo_attribute()?;
            ensure(standalone == "yes" || standalone == "no")?;
            self.standalone = standalone == "yes";
            self.skip_space();
        }
        ensure(self.eat("?>"))
    }

    fn processing_instruction(&mut self) -> Option<()> {
        ensure(!self.name()?.eq_ignore_ascii_case("xml"))?;
        if self.eat("?>") {
            return Some(());
        }
        ensure(self.skip_space())?;
        while !self.eat("?>") {
            ensure(self.peek(0).is_some_and(is_xml_char))?;
            self.position += 1;
        }
        Some(())
    }

    fn comment(&mut self) -> Option<()> {
        while !self.starts_with("--") {
            ensure(self.peek(0).is_some_and(is_xml_char))?;
            self.position += 1;
        }
        ensure(self.eat("-->"))
    }

    fn doctype(&mut self) -> Option<()> {
        ensure(self.skip_space())?;
        self.name()?;
        self.has_doctype = true;
        self.skip_space();
        let public = self.eat("PUBLIC");
        if public {
            ensure(self.skip_space())?;
            self.quoted(|c| flags(c) & PUBLIC_ID != 0)?;
        }
        if public || self.eat("SYSTEM") {
            self.external_dtd = true;
            ensure(self.skip_space())?;
            self.quoted(is_xml_char)?;
        }
        self.skip_space();
        if self.eat("[") {
            self.internal_subset()?;
            self.skip_space();
        }
        ensure(self.eat(">"))
    }

    fn internal_subset(&mut self) -> Option<()> {
        loop {
            self.skip_space();
            if self.eat("]") {
                return Some(());
            } else if self.eat("%") {
                let name = self.name()?;
                ensure(self.eat(";"))?;
                // 替换文本必须本身是标记声明
                let text = self.parameter_entities.get(&name).map(|text| text.trim());
                ensure(text.is_some_and(|text| text.is_empty() || text.starts_with('<')))?;
            } else if self.eat("<!--") {
                self.comment()?;
            } else if self.eat("<?") {
                self.processing_instruction()?;
            } else if self.eat("<!ENTITY") {
                self.entity_declaration()?;
            } else {
                ensure(
                    ["<!ELEMENT", "<!ATTLIST", "<!NOTATION"]
                        .iter()
                        .any(|declaration| self.eat(declaration)),
                )?;
                self.skip_declaration()?;
            }
        }
    }

    fn entity_declaration(&mut self) -> Option<()> {
        ensure(self.skip_space())?;
        let parameter = self.eat("%");
        ensure(!parameter || self.skip_space())?;
        let name = self.name()?;
        ensure(self.skip_space())?;
        let value = match self.peek(0) {
            Some('"' | '\'') => Some(self.quoted(is_xml_char)?),
            _ => None,
        };
        if parameter {
            self.parameter_entities
                .insert(name, value.unwrap_or_default());
        } else {
            let usable = value.is_some_and(|value| !value.contains('<'));
            self.entities.entry(name).or_insert(usable);
        }
        self.skip_declaration()
    }

    /// 跳到标记声明结尾的 `>`，引号里的不算。
    fn skip_declaration(&mut self) -> Option<()> {
        let mut quote = None;
        while let Some(c) = self.peek(0) {
            self.position += 1;
            match quote {
                Some(open) if open == c => quote = None,
                Some(_) => {}
                None if c == '>' => return Some(()),
                None if matches!(c, '"' | '\'') => quote = Some(c),
                None => ensure(is_xml_char(c))?,
            }
        }
        None
    }

    fn start_tag(&mut self) -> Option<XmlName> {
        let name = self.name()?;
        let mut names = HashSet::new();
        let mut attributes = Vec::new();
        loop {
            let spaced = self.skip_space();
            if self.eat(">") || self.eat("/>") {
                break;
            }
            ensure(spaced)?;
            let name = self.name()?;
            self.skip_space();
            ensure(self.eat("="))?;
            self.skip_space();
            let value = self.attribute_value()?;
            let (prefix, local) = self.split_name(&name)?;
            ensure(names.insert(name))?;
            attributes.push(Attribute {
                prefix,
                local,
                value,
            });
        }
        self.resolve(&name, &attributes)
    }

    /// 解析命名空间：前缀必须已绑定，展开后不能有同名属性。
    fn resolve(&self, name: &str, attributes: &[Attribute]) -> Option<XmlName> {
        let mut bindings = HashMap::from([("xml", XML_NS)]);
        let mut default_namespace = "";
        for attribute in attributes {
            let (local, value) = (attribute.local.as_str(), attribute.value.as_str());
            if attribute.prefix.is_empty() && local == "xmlns" {
                ensure(value != XML_NS && value != XMLNS_NS)?;
                default_namespace = value;
            } else if attribute.prefix == "xmlns" {
                ensure(
                    local != "xmlns"
                        && value != XMLNS_NS
                        && (local == "xml") == (value == XML_NS)
                        && (self.version11 || !value.is_empty()),
                )?;
                if value.is_empty() {
                    bindings.remove(local);
                } else {
                    bindings.insert(local, value);
                }
            }
        }
        let mut expanded = HashSet::new();
        for Attribute { prefix, local, .. } in attributes {
            if prefix == "xmlns" || (prefix.is_empty() && local == "xmlns") {
                continue;
            }
            let namespace = if prefix.is_empty() {
                ""
            } else {
                bindings.get(prefix.as_str())?
            };
            ensure(expanded.insert((namespace, local)))?;
        }
        let (prefix, local) = self.split_name(name)?;
        let namespace = if prefix.is_empty() {
            default_namespace
        } else {
            bindings.get(prefix.as_str())?
        };
        Some(XmlName {
            namespace: namespace.to_owned(),
            local,
        })
    }

    /// 拆成前缀与本地名。以冒号开头的名字，XML 1.0 整体当作本地名，XML 1.1 报错。
    fn split_name(&self, name: &str) -> Option<(String, String)> {
        match name.split_once(':') {
            None => Some((String::new(), name.to_owned())),
            Some(("", _)) if !self.version11 => Some((String::new(), name.to_owned())),
            Some((prefix, local)) => {
                ensure(!prefix.is_empty() && !local.is_empty() && !local.contains(':'))?;
                Some((prefix.to_owned(), local.to_owned()))
            }
        }
    }

    fn attribute_value(&mut self) -> Option<String> {
        let quote = self.peek(0).filter(|c| matches!(c, '"' | '\''));
        ensure(quote.is_some())?;
        self.position += 1;
        let mut value = String::new();
        while let Some(c) = self.peek(0) {
            self.position += 1;
            if Some(c) == quote {
                return Some(value);
            }
            if c == '&' {
                value.extend(self.reference()?);
                continue;
            }
            ensure(c != '<' && is_xml_char(c))?;
            value.push(c);
        }
        None
    }

    /// `&` 之后的引用；声明过的实体与外部子集里可能声明的实体不展开，返回 `None`。
    fn reference(&mut self) -> Option<Option<char>> {
        if self.eat("#") {
            let radix = if self.eat("x") { 16 } else { 10 };
            let mut code = None;
            while let Some(digit) = self.peek(0).and_then(|c| c.to_digit(radix)) {
                let next = code.unwrap_or(0) * radix + digit;
                self.position += 1;
                ensure(next <= 0x10_ffff)?;
                code = Some(next);
            }
            ensure(self.eat(";"))?;
            let c = code.and_then(char::from_u32).filter(|c| is_xml_char(*c));
            return c.map(Some);
        }
        let name = self.name()?;
        ensure(self.eat(";"))?;
        Some(match name.as_str() {
            "lt" => Some('<'),
            "gt" => Some('>'),
            "amp" => Some('&'),
            "quot" => Some('"'),
            "apos" => Some('\''),
            _ => {
                let undeclared = self.external_dtd && !self.standalone;
                ensure(self.entities.get(&name).copied().unwrap_or(undeclared))?;
                None
            }
        })
    }
}
