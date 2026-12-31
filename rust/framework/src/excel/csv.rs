//! CSV 解析，规则同 commons-csv 1.14.1 `CSVFormat.DEFAULT`（Fesod 读取 CSV 的默认格式）。

use crate::common::util::str::{decode_utf8, is_java_whitespace};

/// 按 UTF-8 解码（去掉开头的 BOM，非法字节替换为 U+FFFD）后逐条读取记录：
/// - 逗号分隔，CR、LF、CRLF 都是换行，空行不算记录；
/// - 字段以双引号开头时到配对的双引号结束，`""` 表示一个双引号，其间可以有逗号和换行；
/// - 结束的双引号之后只能是空白，否则报错；
/// - 双引号到结尾都没有配对时，丢弃这条记录并正常结束（Fesod `isBenignCsvParseException`）。
pub(super) fn read_records(content: &[u8]) -> Result<Vec<Vec<String>>, String> {
    let text = decode_utf8(content.strip_prefix(b"\xef\xbb\xbf").unwrap_or(content));
    let mut chars = text.chars().peekable();
    let mut records = Vec::new();
    let mut record = Vec::new();
    loop {
        if record.is_empty() {
            while chars.next_if(|c| matches!(c, '\r' | '\n')).is_some() {}
            if chars.peek().is_none() {
                return Ok(records);
            }
        }
        let mut value = String::new();
        let quoted = chars.next_if_eq(&'"').is_some();
        if quoted {
            loop {
                match chars.next() {
                    Some('"') if chars.next_if_eq(&'"').is_some() => value.push('"'),
                    Some('"') => break,
                    Some(c) => value.push(c),
                    None => return Ok(records),
                }
            }
        }
        let end = loop {
            match chars.next() {
                end @ (None | Some(',' | '\r' | '\n')) => break end,
                // 未加引号字段保留内部空白；只有引号闭合后的尾随空白才忽略。
                Some(c) if !quoted => value.push(c),
                Some(c) if quoted && is_java_whitespace(c) => {}
                Some(_) => {
                    return Err(format!(
                        "CSV 第 {} 条记录的双引号之后有多余字符",
                        records.len() + 1
                    ));
                }
            }
        };
        record.push(value);
        if end != Some(',') {
            records.push(std::mem::take(&mut record));
        }
    }
}
