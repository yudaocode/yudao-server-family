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
