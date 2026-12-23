//! 媒体类型及其别名、父类型，对应 Tika 的 `MediaType`、`MediaTypeRegistry`。

use std::collections::{BTreeMap, HashMap};

pub(super) const OCTET_STREAM: &str = "application/octet-stream";
pub(super) const TEXT_PLAIN: &str = "text/plain";
const EMPTY: &str = "application/x-empty";
const APPLICATION_XML: &str = "application/xml";
const APPLICATION_ZIP: &str = "application/zip";

/// 继承链的长度上限。Java 遇到环会栈溢出，这里按不是父子关系处理。
const MAX_SUPERTYPE_DEPTH: usize = 256;

/// 小写的 `type/subtype` 加按键排序的参数；`text` 是规范写法，相等与查找都按它。
#[derive(Clone, Debug)]
pub(super) struct MediaType {
    pub(super) text: String,
    slash: usize,
    params: BTreeMap<String, String>,
}

/// Java 正则的 `\s`。
fn is_space(c: char) -> bool {
    matches!(c, ' ' | '\t'..='\r')
}

fn is_simple_name(name: &str) -> bool {
    !name.is_empty()
        && name
            .bytes()
            .all(|b| matches!(b, b'-' | b'+' | b'.' | b'_' | b'0'..=b'9' | b'a'..=b'z'))
}

/// `MediaType.VALID_CHARS`。
fn is_valid_name(name: &str) -> bool {
    !name.is_empty()
        && !name.contains(|c: char| is_space(c) || "\u{1c}()<>@,;:\\\"/[]?=".contains(c))
}

fn parse_params(text: &str) -> BTreeMap<String, String> {
    let trim = |text: &str| text.trim_matches(|c| c <= ' ').to_owned();
    text.split(';')
        .filter_map(|param| {
            let (key, value) = param.split_once('=').unwrap_or((param, ""));
            let key = trim(key).to_lowercase();
            (!key.is_empty()).then(|| (key, trim(value).trim_matches(['"', '\'']).to_owned()))
        })
        .collect()
}

impl MediaType {
    fn new(kind: &str, subtype: &str, params: BTreeMap<String, String>) -> Self {
        let kind = kind.to_lowercase();
        let mut text = format!("{kind}/{}", subtype.to_lowercase());
        for (key, value) in &params {
            text.push_str("; ");
            text.push_str(key);
            text.push('=');
            let special = |c: char| "()<>@,;:\\\"/[]?=".contains(c);
            if value.contains(|c: char| special(c) || is_space(c)) {
                text.push('"');
                for c in value.chars() {
                    if special(c) {
                        text.push('\\');
                    }
                    text.push(c);
                }
                text.push('"');
            } else {
                text.push_str(value);
            }
        }
        Self {
            text,
            slash: kind.len(),
            params,
        }
    }

    /// `MediaType.parse`：无法解析时为 `None`。
    pub(super) fn parse(text: &str) -> Option<Self> {
        if let Some((kind, subtype)) = text.split_once('/')
            && is_simple_name(kind)
            && is_simple_name(subtype)
        {
            return Some(Self {
                text: text.to_owned(),
                slash: kind.len(),
                params: BTreeMap::new(),
            });
        }
        let split_name = |name: &str| {
            let (kind, subtype) = name.split_once('/')?;
            let (kind, subtype) = (kind.trim_matches(is_space), subtype.trim_matches(is_space));
            (is_valid_name(kind) && is_valid_name(subtype))
                .then(|| (kind.to_owned(), subtype.to_owned()))
        };
        let (head, tail) = text.split_once(';').unwrap_or((text, ""));
        if let Some((kind, subtype)) = split_name(head) {
            return Some(Self::new(&kind, &subtype, parse_params(tail)));
        }
        // TIKA-350：`charset=...; type/subtype`
        let charset = head.trim_matches(is_space);
        if !charset.to_ascii_lowercase().starts_with("charset") || !charset.contains('=') {
            return None;
        }
        let (kind, subtype) = split_name(tail)?;
        Some(Self::new(&kind, &subtype, parse_params(charset)))
    }

    fn kind(&self) -> &str {
        &self.text[..self.slash]
    }

    fn subtype(&self) -> &str {
        let subtype = &self.text[self.slash + 1..];
        if self.params.is_empty() {
            return subtype;
        }
        subtype.split_once(';').map_or(subtype, |(name, _)| name)
    }

    /// 去掉参数。
    fn base(&self) -> Self {
        Self::new(self.kind(), self.subtype(), BTreeMap::new())
    }
}

/// 别名与「子类型 -> 父类型」的登记表，键是类型的规范写法。
#[derive(Default)]
pub(super) struct MediaTypeRegistry {
    canonical: HashMap<String, MediaType>,
    supertypes: HashMap<String, MediaType>,
}

impl MediaTypeRegistry {
    pub(super) fn add_type(&mut self, media: &MediaType) {
        self.canonical.insert(media.text.clone(), media.clone());
    }

    pub(super) fn add_alias(&mut self, media: &MediaType, alias: &MediaType) {
        self.canonical.insert(alias.text.clone(), media.clone());
    }

    pub(super) fn add_supertype(&mut self, media: &MediaType, supertype: MediaType) {
        self.supertypes.insert(media.text.clone(), supertype);
    }

    /// 把别名换成规范类型，保留参数。
    pub(super) fn normalize(&self, media: &MediaType) -> MediaType {
        let Some(canonical) = self.canonical.get(&media.base().text) else {
            return media.clone();
        };
        if media.params.is_empty() {
            return canonical.clone();
        }
        let mut params = canonical.params.clone();
        params.extend(media.params.clone());
        MediaType::new(canonical.kind(), canonical.subtype(), params)
    }

    /// 登记的父类型优先；没有登记时依次按参数、`+xml`、`+zip`、`text/*`、`*empty*` 推断，最后归到
    /// `application/octet-stream`。
    fn supertype(&self, media: &MediaType) -> Option<MediaType> {
        if let Some(supertype) = self.supertypes.get(&media.text) {
            return Some(supertype.clone());
        }
        if !media.params.is_empty() {
            return Some(media.base());
        }
        let inferred = if media.subtype().ends_with("+xml") {
            APPLICATION_XML
        } else if media.subtype().ends_with("+zip") {
            APPLICATION_ZIP
        } else if media.kind() == "text" && media.text != TEXT_PLAIN {
            TEXT_PLAIN
        } else if media.kind().contains("empty") && media.text != EMPTY {
            EMPTY
        } else if media.text != OCTET_STREAM {
            OCTET_STREAM
        } else {
            return None;
        };
        MediaType::parse(inferred)
    }

    /// `media` 是否是 `ancestor` 的真子类型。
    pub(super) fn is_specialization_of(&self, media: &MediaType, ancestor: &str) -> bool {
        std::iter::successors(self.supertype(media), |media| self.supertype(media))
            .take(MAX_SUPERTYPE_DEPTH)
            .any(|media| media.text == ancestor)
    }
}
