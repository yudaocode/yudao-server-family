//! 按内容与文件名识别文件类型，对应 Apache Tika 3.3.1 的 `tika-core`。
//!
//! Java 只依赖 `tika-core`，`new Tika()` 等价于 `MimeTypes`：先按头部字节与 XML 根元素识别，再把文件名当线索
//! 细分。规则取自 Tika 自带的 `tika-mimetypes.xml`（`resources/tika/`，见同目录 NOTICE），期望结果由 Java
//! 实跑得到，见 `tests.rs`。

mod magic;
mod media_type;
mod reader;
mod uri;
mod xml_chars;
mod xml_root;

#[cfg(test)]
pub(super) mod tests;

use std::cmp::Reverse;
use std::collections::HashMap;
use std::sync::LazyLock;

use regex::Regex;

use magic::Magic;
use media_type::{MediaType, MediaTypeRegistry, OCTET_STREAM, TEXT_PLAIN};
use uri::Uri;
use xml_root::{XmlName, extract_root_element};

/// 只看头部 64KB。
const HEADER_LENGTH: usize = 64 * 1024;

static MIME_TYPES: LazyLock<MimeTypes> =
    LazyLock::new(|| reader::read(include_str!("../../../resources/tika/tika-mimetypes.xml")));

/// 按内容匹配到的类型；同一份内容换文件名识别时不必重新匹配。
pub(super) struct Content(Vec<usize>);

impl Content {
    pub(super) fn new(data: &[u8]) -> Self {
        let head = &data[..data.len().min(HEADER_LENGTH)];
        Self(LazyLock::force(&MIME_TYPES).match_content(head))
    }

    /// `Tika.detect(byte[])` 与 `Tika.detect(byte[], String)`。
    pub(super) fn detect(&self, name: Option<&str>) -> &'static str {
        LazyLock::force(&MIME_TYPES).detect(&self.0, name)
    }
}

/// `Tika.detect(String)`：只按文件名识别。
pub(super) fn detect_by_name(name: &str) -> &'static str {
    let types = LazyLock::force(&MIME_TYPES);
    &types.types[types.find_by_name(name)].media.text
}

/// `MimeType.getExtension`：类型登记的第一个扩展名，带前导 `.`。
pub(super) fn extension(mime: &str) -> Option<&'static str> {
    let types = LazyLock::force(&MIME_TYPES);
    let media = types.registry.normalize(&MediaType::parse(mime)?);
    types.types[*types.index.get(&media.text)?]
        .extension
        .as_deref()
}

struct MimeType {
    media: MediaType,
    /// 根元素的命名空间与本地名。
    roots: Vec<XmlName>,
    extension: Option<String>,
    /// 服务端脚本（php、jsp 等），扩展名在 http 地址里不可信。
    interpreted: bool,
}

/// 类型用它在 `types` 里的下标表示。
struct MimeTypes {
    types: Vec<MimeType>,
    index: HashMap<String, usize>,
    registry: MediaTypeRegistry,
    names: HashMap<String, usize>,
    /// 文件名后缀，通常带前导 `.`。
    extensions: HashMap<String, usize>,
    regexes: Vec<(Regex, usize)>,
    magics: Vec<Magic>,
}

impl MimeTypes {
    fn new() -> Self {
        let mut types = Self {
            types: Vec::new(),
            index: HashMap::new(),
            registry: MediaTypeRegistry::default(),
            names: HashMap::new(),
            extensions: HashMap::new(),
            regexes: Vec::new(),
            magics: Vec::new(),
        };
        for name in [OCTET_STREAM, TEXT_PLAIN, "application/xml"] {
            types.register(name);
        }
        types
    }

    /// `MimeTypes.forName`：取已登记的类型，没有时新建。
    fn register(&mut self, name: &str) -> usize {
        let media = MediaType::parse(name).expect("类型名应合法");
        let canonical = self.registry.normalize(&media).text;
        if let Some(mime) = self.index.get(&canonical) {
            return *mime;
        }
        let mime = self.types.len();
        self.registry.add_type(&media);
        self.index.insert(media.text.clone(), mime);
        self.types.push(MimeType {
            media,
            roots: Vec::new(),
            extension: None,
            interpreted: false,
        });
        mime
    }

    /// `Patterns.add`：没有通配符的是整个文件名，`*` 开头的是后缀，其余按正则。同一写法登记了父子两个类型时
    /// 取父类型。
    fn add_glob(&mut self, pattern: &str, is_regex: bool, mime: usize) {
        if is_regex {
            let regex = Regex::new(&format!(r"\A(?:{pattern})\z")).expect("文件名正则应合法");
            self.regexes.push((regex, mime));
            return;
        }
        let (types, registry) = (&self.types, &self.registry);
        let replaces = |previous: Option<&usize>| {
            previous.is_none_or(|previous| {
                registry.is_specialization_of(&types[*previous].media, &types[mime].media.text)
            })
        };
        if !pattern.contains('*') {
            if replaces(self.names.get(pattern)) {
                self.names.insert(pattern.to_owned(), mime);
            }
            return;
        }
        // `i_*.txt` 这类中间带 `*` 的写法不会生效：`.txt` 后缀先匹配
        if let Some(extension) = pattern.strip_prefix('*') {
            if replaces(self.extensions.get(extension)) {
                self.extensions.insert(extension.to_owned(), mime);
            }
            self.types[mime]
                .extension
                .get_or_insert_with(|| extension.to_owned());
        }
    }

    /// `Magic.compareTo`：优先级高、长度大的在前，再按类型名、描述倒序。
    fn sort_magics(&mut self) {
        let types = &self.types;
        self.magics.sort_by_cached_key(|magic| {
            Reverse((
                magic.priority,
                magic.size,
                types[magic.mime].media.text.clone(),
                magic.text.clone(),
            ))
        });
    }

    /// `MimeTypes.getMimeType(String)`：先按原名，再按小写名；都不匹配时为 `application/octet-stream`。
    fn find_by_name(&self, name: &str) -> usize {
        self.match_name(name)
            .or_else(|| self.match_name(&name.to_lowercase()))
            .unwrap_or(self.index[OCTET_STREAM])
    }

    /// 依次匹配整个文件名、最长的后缀、正则。
    fn match_name(&self, name: &str) -> Option<usize> {
        let suffix = || {
            name.char_indices()
                .find_map(|(index, _)| self.extensions.get(&name[index..]))
        };
        self.names.get(name).or_else(suffix).copied().or_else(|| {
            let regex = self.regexes.iter().find(|(regex, _)| regex.is_match(name));
            regex.map(|(_, mime)| *mime)
        })
    }

    fn detect(&self, candidates: &[usize], name: Option<&str>) -> &str {
        let refines = |hint: &usize| {
            candidates.iter().any(|candidate| {
                hint == candidate
                    || self.registry.is_specialization_of(
                        &self.types[*hint].media,
                        &self.types[*candidate].media.text,
                    )
            })
        };
        // 文件名只能细分内容识别出的类型，不能换成无关的类型
        let mime = name
            .and_then(|name| self.match_resource_name(name))
            .filter(refines)
            .unwrap_or(candidates[0]);
        let media = &self.types[mime].media;
        if self.registry.is_specialization_of(media, OCTET_STREAM) {
            &media.text
        } else {
            OCTET_STREAM
        }
    }

    /// 文件名先当 URI 解析，取路径的最后一段；不合法时用原文。
    fn match_resource_name(&self, name: &str) -> Option<usize> {
        let Some(uri) = Uri::parse(name) else {
            return Some(self.find_by_name(name));
        };
        let path = uri.path?;
        let last = path.rsplit('/').next().filter(|last| !last.is_empty())?;
        let mime = self.find_by_name(last);
        (!uri.is_http || !self.types[mime].interpreted).then_some(mime)
    }

    /// `MimeTypes.getMimeType(byte[])`：优先级最高的全部命中；没有命中时按字节统计区分文本与二进制。
    fn match_content(&self, data: &[u8]) -> Vec<usize> {
        if data.is_empty() {
            return vec![self.index[OCTET_STREAM]];
        }
        let mut matched: Vec<&Magic> = Vec::new();
        for magic in &self.magics {
            if matched
                .last()
                .is_some_and(|last| last.priority > magic.priority)
            {
                break;
            }
            if magic.matches(data) {
                matched.push(magic);
            }
        }
        if matched.is_empty() {
            let mime = if looks_like_text(data) {
                TEXT_PLAIN
            } else {
                OCTET_STREAM
            };
            return vec![self.index[mime]];
        }
        matched
            .iter()
            .map(|magic| self.refine_markup(data, magic.mime))
            .collect()
    }

    /// XML 与 HTML 按根元素细分；声称是 XML 却取不到根元素时，可能是 HTML（TIKA-2419），否则按文本。
    fn refine_markup(&self, data: &[u8], mime: usize) -> usize {
        let is_xml = mime == self.index["application/xml"];
        let html = self.index["text/html"];
        if !is_xml && mime != html {
            return mime;
        }
        if let Some(root) = extract_root_element(data) {
            // 有多个类型匹配时取名字最小的
            return self
                .types
                .iter()
                .enumerate()
                .filter(|(_, kind)| kind.roots.contains(&root))
                .min_by_key(|(_, kind)| &kind.media.text)
                .map_or(mime, |(mime, _)| mime);
        }
        if !is_xml {
            return mime;
        }
        let is_html = self
            .magics
            .iter()
            .any(|magic| magic.mime == html && magic.matches(data));
        if is_html {
            html
        } else {
            self.index[TEXT_PLAIN]
        }
    }
}

/// `TextDetector`：大部分是可打印 ASCII，或首字节与后续字节的数量大致符合 UTF-8。
fn looks_like_text(data: &[u8]) -> bool {
    let mut counts = [0usize; 256];
    for byte in data {
        counts[usize::from(*byte)] += 1;
    }
    let count = |from: usize, to: usize| counts[from..to].iter().sum::<usize>();
    let safe_control = count(0x09, 0x0b) + count(0x0c, 0x0e) + count(0x1b, 0x1c);
    let unsafe_control = count(0, 0x20) - safe_control;
    let ascii = count(0x20, 0x80);
    if unsafe_control * 100 < data.len() * 2 && (ascii + safe_control) * 100 > data.len() * 90 {
        return true;
    }
    let leading = [count(0xc0, 0xe0), count(0xe0, 0xf0), count(0xf0, 0xf8)];
    let characters = ascii + leading.iter().sum::<usize>();
    let expected = leading[0] + 2 * leading[1] + 3 * leading[2];
    let continuation = count(0x80, 0xc0);
    characters > 0
        && continuation <= expected
        && continuation + 3 >= expected
        && count(0xf8, 0x100) == 0
        && unsafe_control * 100 < characters * 2
}
