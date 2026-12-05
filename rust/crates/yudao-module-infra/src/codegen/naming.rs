//! 代码生成用到的 hutool 5.8 字符串工具（`CharSequenceUtil`、`NamingCase`）。

/// `upperFirst`：首字符转大写。
pub(crate) fn upper_first(text: &str) -> String {
    let mut chars = text.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().chain(chars).collect(),
        None => String::new(),
    }
}

/// `lowerFirst`：首字符转小写。
pub(crate) fn lower_first(text: &str) -> String {
    let mut chars = text.chars();
    match chars.next() {
        Some(first) => first.to_lowercase().chain(chars).collect(),
        None => String::new(),
    }
}

/// `removePrefix`：区分大小写地去掉前缀。
pub(crate) fn remove_prefix(text: &str, prefix: &str) -> String {
    if prefix.is_empty() {
        return text.to_owned();
    }
    text.strip_prefix(prefix).unwrap_or(text).to_owned()
}

/// `equalsIgnoreCase`。
pub(crate) fn equals_ignore_case(a: &str, b: &str) -> bool {
    a.to_lowercase() == b.to_lowercase()
}

/// `endWithIgnoreCase`。
pub(crate) fn ends_with_ignore_case(text: &str, suffix: &str) -> bool {
    text.to_lowercase().ends_with(&suffix.to_lowercase())
}

/// `removeSuffixIgnoreCase`。
pub(crate) fn remove_suffix_ignore_case(text: &str, suffix: &str) -> String {
    if !suffix.is_empty() && ends_with_ignore_case(text, suffix) {
        let keep = text.chars().count() - suffix.chars().count();
        return text.chars().take(keep).collect();
    }
    text.to_owned()
}

/// `subBefore(text, separator, false)`：第一个分隔符之前；没有分隔符时为原串。
pub(crate) fn sub_before(text: &str, separator: char) -> String {
    text.split_once(separator)
        .map_or(text, |(before, _)| before)
        .to_owned()
}

/// `subAfter(text, separator, false)`：第一个分隔符之后；没有分隔符时为空串。
pub(crate) fn sub_after(text: &str, separator: char) -> String {
    text.split_once(separator)
        .map_or("", |(_, after)| after)
        .to_owned()
}

/// `toCamelCase(text, '_')`：不含 `_` 时原样返回；否则 `_` 之后的字符大写，其余小写，丢弃 `_`。
pub(crate) fn to_camel_case(text: &str) -> String {
    if !text.contains('_') {
        return text.to_owned();
    }
    let mut out = String::with_capacity(text.len());
    let mut upper = false;
    for c in text.chars() {
        if c == '_' {
            upper = true;
        } else if upper {
            out.extend(c.to_uppercase());
            upper = false;
        } else {
            out.extend(c.to_lowercase());
        }
    }
    out
}

/// `toSymbolCase(text, symbol)`：驼峰转分隔符形式，连续大写按专有名词保留。
pub(crate) fn to_symbol_case(text: &str, symbol: char) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len() + 4);
    for (i, &original) in chars.iter().enumerate() {
        let mut c = original;
        if c.is_uppercase() {
            let pre = i.checked_sub(1).map(|j| chars[j]);
            let next = chars.get(i + 1).copied();
            let next_lower_or_none = next.is_none_or(char::is_lowercase);
            match pre {
                Some(pre) if pre == symbol => {
                    if next_lower_or_none {
                        c = lower_char(c);
                    }
                }
                Some(pre) if pre.is_lowercase() => {
                    out.push(symbol);
                    if next_lower_or_none || next.is_some_and(|n| n.is_ascii_digit()) {
                        c = lower_char(c);
                    }
                }
                Some(_) => {
                    if next.is_some_and(char::is_lowercase) {
                        out.push(symbol);
                        c = lower_char(c);
                    }
                }
                None => {
                    if next_lower_or_none {
                        c = lower_char(c);
                    }
                }
            }
        }
        out.push(c);
    }
    out
}

/// Java `Character.toLowerCase(char)`：单字符映射（多字符映射时保持原样）。
fn lower_char(c: char) -> char {
    let mut lower = c.to_lowercase();
    match (lower.next(), lower.next()) {
        (Some(single), None) => single,
        _ => c,
    }
}

/// `toUnderlineCase`。
pub(crate) fn to_underline_case(text: &str) -> String {
    to_symbol_case(text, '_')
}

/// Java `CodegenBuilder.sanitizeComment`：英文引号换成中文引号。
pub(crate) fn sanitize_comment(comment: &str) -> String {
    comment.replace('"', "“").replace('\'', "‘")
}

/// hutool `StrUtil.count`：不重叠的出现次数。
pub(crate) fn count(text: &str, needle: &str) -> usize {
    if needle.is_empty() {
        return 0;
    }
    text.matches(needle).count()
}

/// yudao `StrUtils.removeLineContains`：按 `\n` 切分（Java `split` 丢弃末尾空串），去掉包含指定内容的行。
pub(crate) fn remove_line_contains(content: &str, sequence: &str) -> String {
    if content.is_empty() || sequence.is_empty() {
        return content.to_owned();
    }
    let mut lines: Vec<&str> = content.split('\n').collect();
    while lines.last() == Some(&"") {
        lines.pop();
    }
    lines
        .into_iter()
        .filter(|line| !line.contains(sequence))
        .collect::<Vec<_>>()
        .join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hutool_naming() {
        assert_eq!(to_underline_case("DictType"), "dict_type");
        assert_eq!(to_underline_case("Demo01Contact"), "demo01_contact");
        assert_eq!(to_underline_case("ABCDef"), "ABC_def");
        assert_eq!(to_underline_case("ABC"), "ABC");
        assert_eq!(to_symbol_case("aBC", '-'), "a-BC");
        assert_eq!(to_symbol_case("Demo03Student", '-'), "demo03-student");
        assert_eq!(to_symbol_case("studentId", '-'), "student-id");
        assert_eq!(to_camel_case("dict_type"), "dictType");
        assert_eq!(to_camel_case("demo01_contact"), "demo01Contact");
        assert_eq!(to_camel_case("Abc"), "Abc");
        assert_eq!(to_camel_case("ab__CD_"), "abCd");
        assert_eq!(sub_before("system_dict_type", '_'), "system");
        assert_eq!(sub_before("dict", '_'), "dict");
        assert_eq!(sub_before("_dict", '_'), "");
        assert_eq!(sub_after("system_dict_type", '_'), "dict_type");
        assert_eq!(sub_after("dict", '_'), "");
        assert_eq!(
            remove_suffix_ignore_case("示例联系人表", "表"),
            "示例联系人"
        );
        assert_eq!(remove_suffix_ignore_case("Users TABLE", "table"), "Users ");
        assert_eq!(remove_prefix("SystemDept", "System"), "Dept");
        assert_eq!(remove_prefix("Dept", "system"), "Dept");
        assert_eq!(sanitize_comment("a\"b'c"), "a“b‘c");
        assert_eq!(remove_line_contains("a\nxb\nc\n\n", "x"), "a\nc");
        assert_eq!(remove_line_contains("\nx\nb", "x"), "\nb");
    }
}
