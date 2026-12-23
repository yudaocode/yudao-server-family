//! 逐条比对 Java 的实跑结果（JDK 17、tika-core 3.3.1）。`testdata/tika_cases.zip` 里是合成的最小文件头语料
//! `corpus/` 与各用例表，生成程序同 Go 端 `internal/infra/file/filetype/testdata`。

use std::collections::HashMap;
use std::io::{Cursor, Read};

use super::*;

/// 压缩包里的全部文件。
pub(in super::super) fn case_files() -> HashMap<String, Vec<u8>> {
    let archive = include_bytes!("testdata/tika_cases.zip").as_slice();
    let mut archive = zip::ZipArchive::new(Cursor::new(archive)).unwrap();
    (0..archive.len())
        .map(|index| {
            let mut file = archive.by_index(index).unwrap();
            let mut content = Vec::new();
            file.read_to_end(&mut content).unwrap();
            (file.name().unwrap().into_owned(), content)
        })
        .collect()
}

/// 制表符分隔的用例表。
pub(in super::super) fn rows<'a>(
    files: &'a HashMap<String, Vec<u8>>,
    name: &str,
) -> Vec<Vec<&'a str>> {
    let text = str::from_utf8(&files[name]).unwrap();
    text.lines()
        .map(|line| line.split('\t').collect())
        .collect()
}

/// `\N` 为 null，`\\` 为反斜杠，`\uXXXX` 为 UTF-16 码元。
fn unescape(text: &str) -> Option<String> {
    if text == r"\N" {
        return None;
    }
    let mut units: Vec<u16> = Vec::new();
    let mut rest = text;
    while let Some(c) = rest.chars().next() {
        if let Some(code) = rest.strip_prefix(r"\u") {
            units.push(u16::from_str_radix(&code[..4], 16).unwrap());
            rest = &code[4..];
        } else {
            units.extend_from_slice(c.encode_utf16(&mut [0; 2]));
            rest = &rest[c.len_utf8() * if c == '\\' { 2 } else { 1 }..];
        }
    }
    Some(String::from_utf16_lossy(&units))
}

/// 汇总不一致的条目，避免一条失败就看不到其余的。
fn check(total: usize, expected_total: usize, failures: Vec<String>) {
    assert_eq!(total, expected_total, "用例条数不对，用例表可能被截短");
    let shown = failures[..failures.len().min(30)].join("\n");
    assert!(
        failures.is_empty(),
        "{} 条不一致：\n{shown}",
        failures.len()
    );
}

#[test]
fn detect_matches_tika() {
    let files = case_files();
    let rows = rows(&files, "detect_cases.tsv");
    let mut failures = Vec::new();
    for row in &rows {
        let data = &files[&format!("corpus/{}.bin", row[0])];
        let actual = Content::new(data).detect(unescape(row[1]).as_deref());
        if actual != row[2] {
            failures.push(format!("{} {}：{actual}，Java {}", row[0], row[1], row[2]));
        }
    }
    check(rows.len(), 2210, failures);
}

/// 每条规则合成的命中样本，以及截断、加前缀、后接 HTML 的变体。
#[test]
fn magic_samples_match_tika() {
    let files = case_files();
    let rows = rows(&files, "magic_samples.tsv");
    let mut failures = Vec::new();
    for row in &rows {
        let actual = Content::new(&hex::decode(row[0]).unwrap()).detect(None);
        if actual != row[2] {
            failures.push(format!("{}：{actual}，Java {}", row[0], row[2]));
        }
    }
    check(rows.len(), 4235, failures);
}

#[test]
fn detect_by_name_matches_tika() {
    let files = case_files();
    let rows = rows(&files, "name_cases.tsv");
    let mut failures = Vec::new();
    for row in &rows {
        let actual = detect_by_name(&unescape(row[0]).unwrap());
        if actual != row[1] {
            failures.push(format!("{}：{actual}，Java {}", row[0], row[1]));
        }
    }
    check(rows.len(), 444, failures);
}

#[test]
fn extension_matches_tika() {
    let files = case_files();
    let rows = rows(&files, "ext_cases.tsv");
    let mut failures = Vec::new();
    for row in &rows {
        let Some(mime) = unescape(row[0]) else {
            continue;
        };
        let actual = extension(&mime).unwrap_or_default();
        let expected = unescape(row[1]).unwrap_or_default();
        if actual != expected {
            failures.push(format!("{mime}：{actual}，Java {expected}"));
        }
    }
    check(rows.len(), 112, failures);
}

#[test]
fn xml_root_matches_xerces() {
    let files = case_files();
    let rows = rows(&files, "xml_root_cases.tsv");
    let mut failures = Vec::new();
    for row in &rows {
        let source = row[1]
            .replace(r"\n", "\n")
            .replace(r"\t", "\t")
            .replace(r"\u0001", "\u{1}")
            .replace(r"\ufeff", "\u{feff}");
        let actual = extract_root_element(source.as_bytes()).map_or("NULL".to_owned(), |root| {
            format!("{{{}}}{}", root.namespace, root.local)
        });
        if actual != row[0] {
            failures.push(format!("{}：{actual}，Java {}", row[1], row[0]));
        }
    }
    check(rows.len(), 100, failures);
}

/// 调用方依赖的几条行为，用例表里也有，这里写明意图。
#[test]
fn name_only_refines_content() {
    let svg = br#"<svg xmlns="http://www.w3.org/2000/svg"/>"#;
    for (data, name, expected) in [
        (svg.as_slice(), "a.png", "image/svg+xml"),
        (b"hello", "a.png", "text/plain"),
        (b"hello", "a.csv", "text/csv"),
        (b"", "dir/a.png", "image/png"),
        // 文件名当 URI 解析：片段、查询串不算，`scheme:` 开头的没有路径，不合法时用原文
        (b"", "a#b.png", OCTET_STREAM),
        (b"", "a.png?x=.txt", "image/png"),
        (b"", "a:b.png", OCTET_STREAM),
        (b"", "a b.png", "image/png"),
        (b"", "a%zz.png", "image/png"),
    ] {
        let actual = Content::new(data).detect(Some(name));
        assert_eq!(actual, expected, "{name}");
    }
}
