//! 按文件头部字节匹配，对应 Tika 的 `Magic`、`Clause`、`MagicDetector`。

use regex::bytes::{Regex, RegexBuilder};

/// 正则规则每次匹配的窗口大小。
const REGEX_WINDOW: usize = 8 * 1024;

/// 某个类型的一条规则。
pub(super) struct Magic {
    /// 所属类型在 `MimeTypes.types` 里的下标。
    pub(super) mime: usize,
    pub(super) priority: i32,
    pub(super) size: usize,
    /// `Magic.toString`，只用于排序。
    pub(super) text: String,
    clause: Clause,
}

impl Magic {
    pub(super) fn new(mime: usize, priority: i32, clause: Clause) -> Self {
        Self {
            mime,
            priority,
            size: clause.size(),
            text: format!("[{priority}/{}]", clause.text()),
            clause,
        }
    }

    pub(super) fn matches(&self, data: &[u8]) -> bool {
        self.clause.matches(data)
    }
}

pub(super) enum Clause {
    Match { text: String, detector: Detector },
    And(Vec<Clause>),
    Or(Vec<Clause>),
    MinShouldMatch(usize, Vec<Clause>),
}

impl Clause {
    fn matches(&self, data: &[u8]) -> bool {
        match self {
            Self::Match { detector, .. } => detector.matches(data),
            Self::And(clauses) => clauses.iter().all(|clause| clause.matches(data)),
            Self::Or(clauses) => clauses.iter().any(|clause| clause.matches(data)),
            Self::MinShouldMatch(min, clauses) => {
                clauses
                    .iter()
                    .filter(|clause| clause.matches(data))
                    .take(*min)
                    .count()
                    == *min
            }
        }
    }

    fn size(&self) -> usize {
        match self {
            Self::Match { detector, .. } => detector.size,
            Self::And(clauses) => clauses.iter().map(Self::size).sum(),
            Self::Or(clauses) | Self::MinShouldMatch(_, clauses) => {
                clauses.iter().map(Self::size).max().unwrap_or(0)
            }
        }
    }

    fn text(&self) -> String {
        let join = |clauses: &[Self]| {
            let parts: Vec<_> = clauses.iter().map(Self::text).collect();
            format!("[{}]", parts.join(", "))
        };
        match self {
            Self::Match { text, .. } => text.clone(),
            Self::And(clauses) => format!("and{}", join(clauses)),
            Self::Or(clauses) => format!("or{}", join(clauses)),
            Self::MinShouldMatch(min, clauses) => {
                format!("minShouldMatch (min: {min}) {}", join(clauses))
            }
        }
    }
}

enum Pattern {
    Bytes {
        pattern: Vec<u8>,
        mask: Vec<u8>,
        ignore_case: bool,
    },
    Regex(Regex),
    /// `regex` 不支持反向引用与环视，这两条规则手写。
    Handwritten(fn(&[u8]) -> bool),
}

/// 在起始位置 `begin..=begin + span` 上逐个尝试匹配。
pub(super) struct Detector {
    begin: usize,
    span: usize,
    size: usize,
    pattern: Pattern,
}

impl Detector {
    /// 对应 `<match type offset value mask>`；内容不合法时为 `None`。
    pub(super) fn parse(
        kind: &str,
        offset: Option<&str>,
        value: &str,
        mask: Option<&str>,
    ) -> Option<Self> {
        let offset = offset.unwrap_or("0");
        let (begin, end) = offset.split_once(':').unwrap_or((offset, offset));
        let (begin, end) = (begin.parse::<usize>().ok()?, end.parse::<usize>().ok()?);
        let mut pattern = decode_value(value, kind)?;
        let mut mask = match mask {
            Some(mask) => decode_value(mask, kind)?,
            None => Vec::new(),
        };
        let size = pattern.len().max(mask.len());
        pattern.resize(size, 0);
        mask.resize(size, 0xff);
        for (byte, mask) in pattern.iter_mut().zip(&mask) {
            *byte &= mask;
        }
        let pattern = if kind == "regex" {
            compile_regex(&String::from_utf8_lossy(&pattern))?
        } else {
            Pattern::Bytes {
                pattern,
                mask,
                ignore_case: kind == "stringignorecase",
            }
        };
        Some(Self {
            begin,
            span: end.checked_sub(begin)?,
            size,
            pattern,
        })
    }

    /// 内容之后按 0 补齐：固定字节的规则至少要读到自身长度，正则会继续匹配补上的 0。
    fn matches(&self, data: &[u8]) -> bool {
        let Some(data) = data.get(self.begin..) else {
            return false;
        };
        // 从内容末尾起往后全是 0，再往后移动结果不变
        let span = self.span.min(data.len());
        match &self.pattern {
            Pattern::Bytes {
                pattern,
                mask,
                ignore_case,
            } => {
                data.len() >= pattern.len()
                    && (0..=span).any(|start| {
                        pattern.iter().zip(mask).enumerate().all(|(index, (p, m))| {
                            let byte = data.get(start + index).unwrap_or(&0) & m;
                            *p == if *ignore_case {
                                byte.to_ascii_lowercase()
                            } else {
                                byte
                            }
                        })
                    })
            }
            Pattern::Regex(regex) => any_window(data, span, |window| regex.is_match(window)),
            Pattern::Handwritten(matches) => any_window(data, span, matches),
        }
    }
}

fn any_window(data: &[u8], span: usize, matches: impl Fn(&[u8]) -> bool) -> bool {
    let length = REGEX_WINDOW + span;
    let mut buffer = data[..data.len().min(length)].to_vec();
    buffer.resize(length, 0);
    buffer.windows(REGEX_WINDOW).any(matches)
}

/// `Matcher.lookingAt`：从窗口开头匹配，每个字节当作一个 Latin-1 字符。
fn compile_regex(java: &str) -> Option<Pattern> {
    if java.contains(r"\1") {
        return Some(Pattern::Handwritten(is_ms_owner));
    }
    if java.contains("(?<=") {
        return Some(Pattern::Handwritten(is_dbf));
    }
    let mut body = if java.contains("(?s)") {
        java.to_owned()
    } else {
        replace_dot(java)
    };
    // Java 的 `\b` 把 Latin-1 字母也算单词字符；这里只出现在末尾，且前一个字符是字母
    if let Some(head) = body.strip_suffix(r"\b") {
        body = format!(r"{head}(?:\z|[^0-9A-Za-z_\xAA\xB5\xBA\xC0-\xD6\xD8-\xF6\xF8-\xFF])");
    }
    RegexBuilder::new(&format!(r"\A(?:{body})"))
        .unicode(false)
        .build()
        .ok()
        .map(Pattern::Regex)
}

/// 没有 `(?s)` 时，Java 的 `.` 不匹配 `\n`、`\r`、`\x85`。
fn replace_dot(java: &str) -> String {
    let mut result = String::with_capacity(java.len());
    let (mut escaped, mut in_class) = (false, false);
    for c in java.chars() {
        if c == '.' && !escaped && !in_class {
            result.push_str(r"[^\n\r\x85]");
            continue;
        }
        if !escaped {
            in_class = c == '[' || (in_class && c != ']');
        }
        escaped = c == '\\' && !escaped;
        result.push(c);
    }
    result
}

/// `application/x-ms-owner`：`(?s)^([\x05-\x0F])[\x00\x20-\x7E]{10}.{43}\1\x00`。
fn is_ms_owner(data: &[u8]) -> bool {
    matches!(data[0], 0x05..=0x0f)
        && data[1..=10].iter().all(|b| matches!(b, 0 | 0x20..=0x7e))
        && data[54] == data[0]
        && data[55] == 0
}

/// `application/x-dbf`：首字节与第 3、4 字节在给定范围，8-9、10-11 两组各满足一侧，偏移 43 之前最近的 0
/// 与它之间不超过 10 个字节，偏移 43 是大写字母、`@` 或 `+`。
fn is_dbf(data: &[u8]) -> bool {
    matches!(
        data[0],
        0x02 | 0x03 | 0x30 | 0x31 | 0x32 | 0x43 | 0x63 | 0x83 | 0x8b | 0xcb | 0xf5 | 0xe5 | 0xfb
    ) && matches!(data[2], 0x01..=0x0c)
        && matches!(data[3], 0x01..=0x1f)
        && (data[9] != 0 || data[8] >= 0x41)
        && (data[10] > 1 || data[11] != 0)
        && data[32..43].contains(&0)
        && matches!(data[43], b'A'..=b'Z' | b'@' | b'+')
}

/// `MagicDetector.decodeValue`：数值类型默认八进制，`0x` 开头为十六进制。
fn decode_value(value: &str, kind: &str) -> Option<Vec<u8>> {
    let (digits, radix) = match value.strip_prefix("0x") {
        Some(digits) => (digits, 16),
        None => (value, 8),
    };
    let number = || i64::from_str_radix(digits, radix).ok();
    Some(match kind {
        "string" | "regex" | "unicodeLE" | "unicodeBE" => decode_string(value, kind)?,
        "stringignorecase" => decode_string(&value.to_lowercase(), kind)?,
        "byte" => digits.as_bytes().to_vec(),
        "host16" | "little16" => (number()? as u16).to_le_bytes().to_vec(),
        "big16" => (number()? as u16).to_be_bytes().to_vec(),
        "host32" | "little32" => (number()? as u32).to_le_bytes().to_vec(),
        "big32" => (number()? as u32).to_be_bytes().to_vec(),
        _ => return None,
    })
}

/// `MagicDetector.decodeString`：`0x` 开头是十六进制串；否则处理 `\\`、`\xHH`、`\r`、`\n` 与八进制转义，
/// 反斜杠后不是这几种时得到一个 0，后面的字符照常处理。
fn decode_string(value: &str, kind: &str) -> Option<Vec<u8>> {
    if let Some(digits) = value.strip_prefix("0x") {
        return (0..digits.len() / 2)
            .map(|index| u8::from_str_radix(digits.get(index * 2..index * 2 + 2)?, 16).ok())
            .collect();
    }
    let mut units: Vec<u16> = Vec::new();
    let mut rest = value;
    while let Some(c) = rest.chars().next() {
        rest = &rest[c.len_utf8()..];
        if c != '\\' {
            units.extend_from_slice(c.encode_utf16(&mut [0; 2]));
            continue;
        }
        let used = match rest.chars().next()? {
            '\\' => {
                units.push(b'\\'.into());
                1
            }
            'r' => {
                units.push(b'\r'.into());
                1
            }
            'n' => {
                units.push(b'\n'.into());
                1
            }
            'x' => {
                units.push(u16::from_str_radix(rest.get(1..3)?, 16).ok()?);
                3
            }
            _ => {
                let digits = rest.bytes().take(3).take_while(u8::is_ascii_digit).count();
                let octal = u16::from_str_radix(&format!("0{}", &rest[..digits]), 8).ok()?;
                units.push(octal & 0xff);
                digits
            }
        };
        rest = &rest[used..];
    }
    Some(match kind {
        "unicodeLE" => units.iter().flat_map(|unit| unit.to_le_bytes()).collect(),
        "unicodeBE" => units.iter().flat_map(|unit| unit.to_be_bytes()).collect(),
        _ => units.iter().map(|unit| *unit as u8).collect(),
    })
}
