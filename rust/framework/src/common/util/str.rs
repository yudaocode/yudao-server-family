//! 字符串助手。

/// 只去掉两端不大于 U+0020 的字符（空格与 C0 控制字符），U+00A0、U+2003、U+007F 等保留；与 Rust
/// `str::trim`（按 Unicode 空白）不同。语义同 Java `String#trim`。
pub fn trim_space_and_c0_controls(value: &str) -> &str {
    value.trim_matches(|c: char| c <= ' ')
}

/// 按单个字符分隔，保留开头与中间的空片段，去掉末尾的空片段；输入为空串时得到一个空串。语义同 Java
/// `String#split` 以单个非正则元字符分隔（JDK 的快速路径）。
pub fn split_without_trailing_empty(text: &str, separator: char) -> Vec<&str> {
    let mut parts: Vec<&str> = text.split(separator).collect();
    while parts.len() > 1 && parts.last().is_some_and(|part| part.is_empty()) {
        parts.pop();
    }
    if parts.len() == 1 && parts[0].is_empty() && !text.is_empty() {
        parts.clear();
    }
    parts
}

/// Java `Character.isWhitespace`。
pub fn is_java_whitespace(c: char) -> bool {
    matches!(c,
        '\u{9}'..='\u{d}' | '\u{1c}'..='\u{20}' | '\u{1680}' | '\u{2000}'..='\u{2006}'
        | '\u{2008}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{205f}' | '\u{3000}')
}

/// Spring `StringUtils.hasText`，用于 `likeIfPresent` 等只排除纯空白的条件。
pub fn has_text(text: &str) -> bool {
    !text.chars().all(is_java_whitespace)
}

/// hutool `CharUtil.isBlankChar`。
pub fn is_hutool_blank(c: char) -> bool {
    is_java_whitespace(c)
        || matches!(
            c,
            '\u{00A0}'
                | '\u{2007}'
                | '\u{202F}'
                | '\u{FEFF}'
                | '\u{202A}'
                | '\u{0}'
                | '\u{3164}'
                | '\u{2800}'
                | '\u{200C}'
                | '\u{180E}'
        )
}

/// hutool `StrUtil.isBlank`：空串或全部是 [`is_hutool_blank`] 字符。
pub fn is_hutool_blank_text(text: &str) -> bool {
    text.chars().all(is_hutool_blank)
}

/// JDK 17 `Character.digit(char, 10)` 认可的 BMP 十进制数字：每段 10 个连续码点，此处是各段 `0` 的码点
/// （JDK 17、21 逐个枚举结果一致）。
const JAVA_DIGIT_ZEROS: [u32; 37] = [
    0x0030, 0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6,
    0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80,
    0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0,
    0xFF10,
];

/// 对应 JDK 17 `Integer.parseInt(s, 10)`：可带一个 `+`/`-`，数字含上表的 BMP 十进制数字（BMP 外字符在 Java
/// 里是代理对，必不合法），超出 `int` 范围失败。
pub fn parse_java_int(s: &str) -> Option<i32> {
    let (negative, digits) = match s.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, s.strip_prefix('+').unwrap_or(s)),
    };
    if digits.is_empty() {
        return None;
    }
    // 与 Java 一样按负数累加，`Integer.MIN_VALUE` 才不会溢出
    let mut value: i32 = 0;
    for c in digits.chars() {
        let c = u32::from(c);
        let zero = JAVA_DIGIT_ZEROS
            .iter()
            .find(|zero| (**zero..**zero + 10).contains(&c))?;
        value = value.checked_mul(10)?.checked_sub((c - zero) as i32)?;
    }
    if negative {
        Some(value)
    } else {
        value.checked_neg()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trim_keeps_unicode_spaces() {
        assert_eq!(trim_space_and_c0_controls("\0\t a b \r\n\u{1f}"), "a b");
        assert_eq!(
            trim_space_and_c0_controls("\u{a0}a\u{2003}"),
            "\u{a0}a\u{2003}"
        );
        assert_eq!(trim_space_and_c0_controls(" \u{7f} "), "\u{7f}");
        assert_eq!(trim_space_and_c0_controls("   "), "");
    }

    #[test]
    fn split_drops_trailing_empty_parts() {
        assert_eq!(split_without_trailing_empty("", ' '), vec![""]);
        assert_eq!(split_without_trailing_empty("   ", ' '), Vec::<&str>::new());
        assert_eq!(
            split_without_trailing_empty("a  b  ", ' '),
            vec!["a", "", "b"]
        );
        assert_eq!(split_without_trailing_empty(" a", ' '), vec!["", "a"]);
        assert_eq!(split_without_trailing_empty("a,b,,", ','), vec!["a", "b"]);
    }
}
