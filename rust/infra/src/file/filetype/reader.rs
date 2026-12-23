//! 读取 `tika-mimetypes.xml`，对应 Tika 的 `MimeTypesReader`。文件随程序内嵌，内容不合法时直接 panic。

use quick_xml::events::{BytesStart, Event};
use quick_xml::{Reader, XmlVersion};

use super::MimeTypes;
use super::magic::{Clause, Detector, Magic};
use super::media_type::{MediaType, OCTET_STREAM};
use super::xml_root::XmlName;

/// 一条 `<match>`（`condition` 为自身条件）或 `<magic>`（没有自身条件），以及已读到的子条件。
struct Record {
    condition: Option<Condition>,
    children: Vec<Clause>,
}

enum Condition {
    Clause(Clause),
    MinShouldMatch(usize),
}

pub(super) fn read(xml: &str) -> MimeTypes {
    let mut loader = Loader {
        types: MimeTypes::new(),
        current: None,
        priority: 0,
        records: Vec::new(),
    };
    let mut reader = Reader::from_str(xml);
    loop {
        match reader.read_event().expect("tika-mimetypes.xml 应可解析") {
            Event::Start(element) => loader.start(&element),
            Event::End(element) => loader.end(element.name().as_ref()),
            Event::Empty(element) => {
                loader.start(&element);
                loader.end(element.name().as_ref());
            }
            Event::Eof => break,
            _ => {}
        }
    }
    loader.types.sort_magics();
    loader.types
}

fn attribute(element: &BytesStart<'_>, name: &str) -> Option<String> {
    let attribute = element
        .try_get_attribute(name)
        .expect("tika-mimetypes.xml 的属性应合法")?;
    let value = attribute
        .normalized_value(XmlVersion::Implicit1_0)
        .expect("tika-mimetypes.xml 的属性值应合法");
    Some(value.into_owned())
}

struct Loader {
    types: MimeTypes,
    /// 当前 `<mime-type>` 的下标。
    current: Option<usize>,
    priority: i32,
    /// 未结束的 `<magic>` 与嵌套的 `<match>`。
    records: Vec<Record>,
}

impl Loader {
    fn start(&mut self, element: &BytesStart<'_>) {
        let attribute = |name: &str| attribute(element, name);
        let media_type =
            || MediaType::parse(&attribute("type").unwrap_or_default()).expect("类型名应合法");
        let name = element.name();
        let Some(mime) = self.current else {
            if name.as_ref() == "mime-type" {
                let mime = self.types.register(&attribute("type").unwrap_or_default());
                self.types.types[mime].interpreted =
                    attribute("interpreted").as_deref() == Some("true");
                self.current = Some(mime);
            }
            return;
        };
        let MimeTypes {
            types, registry, ..
        } = &mut self.types;
        match name.as_ref() {
            "alias" => registry.add_alias(&types[mime].media, &media_type()),
            "sub-class-of" => registry.add_supertype(&types[mime].media, media_type()),
            "glob" => {
                if let Some(pattern) = attribute("pattern") {
                    let is_regex = attribute("isregex").as_deref() == Some("true");
                    self.types.add_glob(&pattern, is_regex, mime);
                }
            }
            "root-XML" => types[mime].roots.push(XmlName {
                namespace: attribute("namespaceURI").unwrap_or_default(),
                local: attribute("localName").unwrap_or_default(),
            }),
            "magic" => {
                self.priority = attribute("priority").map_or(50, |priority| {
                    priority.parse().expect("规则的优先级应是数字")
                });
                self.records.push(Record {
                    condition: None,
                    children: Vec::new(),
                });
            }
            "match" => {
                let condition = match attribute("minShouldMatch") {
                    Some(min) => Condition::MinShouldMatch(min.parse().expect("应是数字")),
                    None => Condition::Clause(parse_match(&types[mime].media.text, attribute)),
                };
                self.records.push(Record {
                    condition: Some(condition),
                    children: Vec::new(),
                });
            }
            _ => {}
        }
    }

    fn end(&mut self, name: &str) {
        let Some(mime) = self.current else {
            return;
        };
        match name {
            "mime-type" => self.current = None,
            "match" | "magic" => {
                let record = self.records.pop().expect("match 应在 magic 里");
                let Some(condition) = record.condition else {
                    // `Tika` 以结果是否为 octet-stream 判断命中，它自己的规则不起作用
                    if self.types.types[mime].media.text != OCTET_STREAM {
                        let magics = record.children.into_iter();
                        self.types
                            .magics
                            .extend(magics.map(|clause| Magic::new(mime, self.priority, clause)));
                    }
                    return;
                };
                let clause = combine(condition, record.children);
                let parent = self.records.last_mut().expect("match 应在 magic 里");
                parent.children.push(clause);
            }
            _ => {}
        }
    }
}

fn parse_match(media: &str, attribute: impl Fn(&str) -> Option<String>) -> Clause {
    let kind = attribute("type").unwrap_or_else(|| "string".to_owned());
    let (offset, value, mask) = (attribute("offset"), attribute("value"), attribute("mask"));
    let or_null = |value: &Option<String>| value.as_deref().unwrap_or("null").to_owned();
    let text = [
        media.to_owned(),
        kind.clone(),
        or_null(&offset),
        or_null(&value),
        or_null(&mask),
    ]
    .join(" ");
    let detector =
        value.and_then(|value| Detector::parse(&kind, offset.as_deref(), &value, mask.as_deref()));
    let Some(detector) = detector else {
        panic!("规则不合法：{text}");
    };
    Clause::Match { text, detector }
}

/// `ClauseRecord.stop`：自身条件与子条件都要满足，多个子条件满足其一即可。
fn combine(condition: Condition, mut children: Vec<Clause>) -> Clause {
    match condition {
        Condition::MinShouldMatch(min) => Clause::MinShouldMatch(min, children),
        Condition::Clause(clause) => {
            if children.is_empty() {
                return clause;
            }
            let children = if children.len() == 1 {
                children.remove(0)
            } else {
                Clause::Or(children)
            };
            Clause::And(vec![clause, children])
        }
    }
}
