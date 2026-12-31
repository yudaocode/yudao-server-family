//! Excel 导入：压缩包检查与按表头读取，对应 Java `ExcelUtils#read`。

use std::collections::HashMap;
use std::io::{Cursor, Read};
use std::sync::Arc;

use calamine::{Data, Reader, SheetType, open_workbook_auto_from_rs};

use super::csv;
use super::writer::java_number_string;
use crate::common::exception::{Error, Result};
use crate::common::util::str::{
    decimal_digit, is_java_whitespace, parse_java_int, trim_space_and_c0_controls,
};

/// 导入文件解压后的总字节上限。
pub const MAX_UNZIPPED_BYTES: u64 = 256 * 1024 * 1024;

/// POI `ZipSecureFile`：条目解压超过这个字节数后才检查压缩比。
const ZIP_GRACE_ENTRY_BYTES: u64 = 100 * 1024;

/// POI `ZipSecureFile.MIN_INFLATE_RATIO = 0.01`：解压后不超过压缩大小的 100 倍。
const ZIP_MAX_INFLATE_RATIO: u64 = 100;

/// Fesod `ExcelTypeEnum` 识别 xlsx、xls 的文件头。
const XLSX_MAGIC: &[u8] = b"PK\x03\x04";
const XLS_MAGIC: &[u8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1";

/// 导入的一行数据。
#[derive(Debug, Clone)]
pub struct ExcelRow {
    columns: Arc<HashMap<String, usize>>,
    cells: Vec<Data>,
}

impl ExcelRow {
    fn cell(&self, header: &str) -> Option<&Data> {
        self.columns
            .get(header)
            .and_then(|index| self.cells.get(*index))
            .filter(|cell| !matches!(cell, Data::Empty))
    }

    /// `String` 字段：文本原样，数值转为字符串（整数不带小数点），空单元格为 `None`。
    pub fn string(&self, header: &str) -> Option<String> {
        self.cell(header).map(data_to_string)
    }

    /// 字典列的原文：只取文本单元格（Fesod `getStringValue()`，数值单元格为 null）。
    pub fn text(&self, header: &str) -> Option<&str> {
        match self.cell(header) {
            Some(Data::String(text)) => Some(text.as_str()),
            _ => None,
        }
    }

    /// `Long` 字段：数值取整数部分，文本按 [`parse_long`] 转换；无法转换时报系统异常
    /// （Java Fesod 抛 `ExcelDataConvertException`，由全局异常处理返回 500）。
    pub fn long(&self, header: &str) -> Result<Option<i64>> {
        match self.cell(header) {
            None => Ok(None),
            Some(Data::Int(value)) => Ok(Some(*value)),
            Some(Data::Float(value)) => Ok(Some(value.trunc() as i64)),
            Some(other) => {
                let text = data_to_string(other);
                parse_long(&text).map(Some).ok_or_else(|| {
                    Error::internal(format!("Excel 列「{header}」的值({text}) 不能转换为 Long"))
                })
            }
        }
    }
}

/// Java `new BigDecimal(text).longValue()`：接受小数、科学计数法与各种文字的数字，只取整数部分，超出范围时取低 64 位。
fn parse_long(text: &str) -> Option<i64> {
    let (number, exponent) = match text.split_once(['e', 'E']) {
        Some((number, exponent)) => (number, i64::from(parse_java_int(exponent)?)),
        None => (text, 0),
    };
    let unsigned = number.strip_prefix(['+', '-']).unwrap_or(number);
    let (integer, fraction) = unsigned.split_once('.').unwrap_or((unsigned, ""));
    let digits = integer
        .chars()
        .chain(fraction.chars())
        .map(decimal_digit)
        .collect::<Option<Vec<_>>>()?;
    if digits.is_empty() {
        return None;
    }
    let scale = fraction.chars().count() as i64 - exponent;
    i32::try_from(scale).ok()?;
    // 末尾补 64 个以上的 0 时低 64 位全是 0
    if scale <= -64 {
        return Some(0);
    }
    let length = (digits.len() as i64 - scale).max(0) as usize;
    let value = digits
        .into_iter()
        .chain(std::iter::repeat(0))
        .take(length)
        .fold(0_i64, |value, digit| {
            value.wrapping_mul(10).wrapping_add(i64::from(digit))
        });
    Some(if number.starts_with('-') {
        value.wrapping_neg()
    } else {
        value
    })
}

fn data_to_string(data: &Data) -> String {
    match data {
        Data::String(text) | Data::DateTimeIso(text) | Data::DurationIso(text) => text.clone(),
        Data::Int(value) => value.to_string(),
        Data::Float(value) => java_number_string(*value),
        Data::Bool(value) => value.to_string(),
        Data::DateTime(value) => java_number_string(value.as_f64()),
        Data::Error(error) => error.to_string(),
        Data::Empty => String::new(),
    }
}

/// Fesod 读取默认 `autoTrim`：文本按 Java `String.trim()` 去掉首尾 `<= ' '` 的字符，
/// 去完为空时按空单元格处理（`ReadCellData#checkEmpty`）。
fn auto_trim(cell: &Data) -> Data {
    match cell {
        Data::String(text) => {
            let trimmed = trim_space_and_c0_controls(text);
            if trimmed.is_empty() {
                Data::Empty
            } else {
                Data::String(trimmed.to_owned())
            }
        }
        other => other.clone(),
    }
}

fn is_blank_row(cells: &[Data]) -> bool {
    cells.iter().all(|cell| match cell {
        Data::Empty => true,
        Data::String(text) => text.is_empty(),
        _ => false,
    })
}

/// 计数的读取器：统计实际解压出的字节数。
struct Counting<R> {
    inner: R,
    count: u64,
}

impl<R: Read> Read for Counting<R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let read = self.inner.read(buf)?;
        self.count += read as u64;
        Ok(read)
    }
}

/// 严格的 XML 结构检查：结束标签与开始标签同名、到结尾时没有未闭合的元素。
fn check_well_formed(reader: impl Read) -> std::result::Result<(), String> {
    use quick_xml::events::Event;

    let mut xml = quick_xml::Reader::from_reader(std::io::BufReader::new(reader));
    xml.config_mut().check_end_names = true;
    let mut buf = Vec::new();
    let mut depth: usize = 0;
    loop {
        match xml.read_event_into(&mut buf) {
            Ok(Event::Start(_)) => depth += 1,
            Ok(Event::End(_)) => {
                depth = depth
                    .checked_sub(1)
                    .ok_or_else(|| "多余的结束标签".to_owned())?;
            }
            Ok(Event::Eof) if depth == 0 => return Ok(()),
            Ok(Event::Eof) => return Err("缺少结束标签".to_owned()),
            Ok(_) => {}
            Err(error) => return Err(error.to_string()),
        }
        buf.clear();
    }
}

/// zip 格式（xlsx、ods）逐条目解压一遍：按实际字节数检查总量与压缩比（声明的大小可以伪造），
/// 同时检查 XML 条目的结构。
fn check_package(content: &[u8], max_total: u64) -> Result<()> {
    if !content.starts_with(b"PK") {
        return Ok(());
    }
    let mut archive = zip::ZipArchive::new(Cursor::new(content)).map_err(Error::internal)?;
    let mut total: u64 = 0;
    for index in 0..archive.len() {
        let mut entry = archive.by_index(index).map_err(Error::internal)?;
        let name = entry.name().map_err(Error::internal)?.into_owned();
        let compressed = entry.compressed_size();
        let remaining = max_total - total;
        let mut counted = Counting {
            inner: (&mut entry).take(remaining + 1),
            count: 0,
        };
        let structure = if name.ends_with(".xml") || name.ends_with(".rels") {
            check_well_formed(&mut counted)
        } else {
            Ok(())
        };
        std::io::copy(&mut counted, &mut std::io::sink()).map_err(Error::internal)?;
        let read = counted.count;
        total += read;
        if total > max_total {
            return Err(Error::internal(format!(
                "Excel 文件解压后超过 {max_total} 字节"
            )));
        }
        if read > ZIP_GRACE_ENTRY_BYTES && read > compressed.saturating_mul(ZIP_MAX_INFLATE_RATIO) {
            return Err(Error::internal(format!(
                "Excel 文件条目 {name} 的压缩比超过 {ZIP_MAX_INFLATE_RATIO} 倍"
            )));
        }
        structure.map_err(|error| {
            Error::internal(format!("Excel 文件条目 {name} 不是合法的 XML: {error}"))
        })?;
    }
    Ok(())
}

/// 在阻塞线程池执行 [`read_excel`]。
pub async fn read_excel_blocking(content: Vec<u8>) -> Result<Vec<ExcelRow>> {
    tokio::task::spawn_blocking(move || read_excel(&content))
        .await
        .map_err(Error::internal)?
}

/// 表头文字对应的列下标；重名时取第一列。
fn header_columns(header: &[Data]) -> Arc<HashMap<String, usize>> {
    let mut columns = HashMap::new();
    for (index, cell) in header.iter().enumerate() {
        let name = data_to_string(cell);
        let name = trim_space_and_c0_controls(&name);
        if !name.is_empty() {
            columns.entry(name.to_owned()).or_insert(index);
        }
    }
    Arc::new(columns)
}

/// CSV 的单元格都是文本：全是空白时为空单元格，否则去掉首尾 `<= ' '` 的字符（只剩控制字符时得到空字符串）。
/// 与工作表不同，全是空单元格的行（如 `,,`）也算一行数据。
fn read_csv(content: &[u8]) -> Result<Vec<ExcelRow>> {
    let mut records = csv::read_records(content)
        .map_err(Error::internal)?
        .into_iter()
        .map(|record| {
            record
                .into_iter()
                .map(|value| {
                    if value.chars().all(is_java_whitespace) {
                        Data::Empty
                    } else {
                        Data::String(trim_space_and_c0_controls(&value).to_owned())
                    }
                })
                .collect::<Vec<_>>()
        });
    let Some(header) = records.next() else {
        return Ok(Vec::new());
    };
    let columns = header_columns(&header);
    Ok(records
        .map(|cells| ExcelRow {
            columns: columns.clone(),
            cells,
        })
        .collect())
}

/// 对应 `ExcelUtils.read(file, head)`：读取全部工作表，第一行为表头。文件为空时返回空列表；
/// 无法解析的文件或任何一个工作表解析失败都报系统异常（不跳过坏工作表）。
pub fn read_excel(content: &[u8]) -> Result<Vec<ExcelRow>> {
    if content.is_empty() {
        return Ok(Vec::new());
    }
    if !content.starts_with(XLSX_MAGIC) && !content.starts_with(XLS_MAGIC) {
        return read_csv(content);
    }
    check_package(content, MAX_UNZIPPED_BYTES)?;
    let mut workbook =
        open_workbook_auto_from_rs(Cursor::new(content.to_vec())).map_err(Error::internal)?;
    let names: Vec<String> = workbook
        .sheets_metadata()
        .iter()
        .filter(|sheet| matches!(sheet.typ, SheetType::WorkSheet))
        .map(|sheet| sheet.name.clone())
        .collect();
    let mut rows = Vec::new();
    for name in names {
        // calamine `worksheets()` 会静默丢掉解析失败的工作表，这里逐个读取并把错误抛出
        let range = workbook
            .worksheet_range(&name)
            .map_err(|error| Error::internal(format!("Excel 工作表「{name}」解析失败: {error}")))?;
        let mut iter = range.rows();
        let Some(header) = iter.next() else {
            continue;
        };
        let columns = header_columns(header);
        for cells in iter {
            let cells: Vec<Data> = cells.iter().map(auto_trim).collect();
            if is_blank_row(&cells) {
                continue;
            }
            rows.push(ExcelRow {
                columns: columns.clone(),
                cells,
            });
        }
    }
    Ok(rows)
}

#[cfg(test)]
mod tests {
    use rust_xlsxwriter::Workbook;

    use super::*;
    use crate::excel::ExcelSheet;
    use crate::excel_row;

    #[test]
    fn read_skips_blank_rows_and_rejects_bad_long() {
        let mut sheet = ExcelSheet::new("用户列表", &[" 部门编号 "]);
        sheet.push(excel_row!["abc"]);
        sheet.push(excel_row![None::<String>]);
        let bytes = sheet.to_xlsx().unwrap();
        let rows = read_excel(&bytes).unwrap();
        assert_eq!(rows.len(), 1);
        assert!(rows[0].long("部门编号").is_err());
        assert!(read_excel(&[]).unwrap().is_empty());
    }

    /// 不是 xlsx、xls 的内容当 CSV 读。期望值取自固定 Java 9be291b8 的 `ExcelUtils.read`（列 a、b 为 String，n 为 Long）。
    #[test]
    fn csv_follows_fesod() {
        let read = |content: &str| {
            read_excel(content.as_bytes()).and_then(|rows| {
                rows.iter()
                    .map(|row| Ok((row.string("a"), row.string("b"), row.long("n")?)))
                    .collect::<Result<Vec<_>>>()
            })
        };
        let row = |a: Option<&str>, b: Option<&str>, n: Option<i64>| {
            (a.map(str::to_owned), b.map(str::to_owned), n)
        };
        for (content, expected) in [
            ("not an excel file", vec![]),
            ("a,b,n\r\n", vec![]),
            (
                "a,b,n\r\n名,x,1\r\n",
                vec![row(Some("名"), Some("x"), Some(1))],
            ),
            ("\u{feff}a,b,n\nx", vec![row(Some("x"), None, None)]),
            // 其它表头：读到的行没有值
            ("x\ny", vec![row(None, None, None)]),
            // 空行跳过，只有空单元格的行保留
            ("a,b,n\n\r\n,,\n", vec![row(None, None, None)]),
            // 重名的表头取第一列
            ("a,a\n1,2", vec![row(Some("1"), None, None)]),
            // 未加引号字段的内部空格和制表符保留，只去掉两端 Java trim 字符。
            (
                "a,b,n\n left  middle\tinner ,right,1",
                vec![row(Some("left  middle\tinner"), Some("right"), Some(1))],
            ),
            (
                "a,b,n\n\"x \"\"y\"\", z\nw\" ,b\"c,\" 7 \"",
                vec![row(Some("x \"y\", z\nw"), Some("b\"c"), Some(7))],
            ),
            // 双引号没有配对：丢弃最后一条
            ("a,b,n\nx,,\n\"y,1", vec![row(Some("x"), None, None)]),
            // 全是空白为空单元格，只剩控制字符为空字符串
            ("a,b,n\n\u{3000},\0,", vec![row(None, Some(""), None)]),
        ] {
            assert_eq!(read(content).unwrap(), expected, "{content:?}");
        }
        for content in ["a,b,n\n\"x\"y", "a,b,n\n,,z", "a,b,n\n,,\0"] {
            assert!(read(content).is_err(), "{content:?}");
        }
    }

    /// 期望值取自 JDK 17 的 `new BigDecimal(text).longValue()`。
    #[test]
    fn long_follows_big_decimal() {
        for (text, expected) in [
            ("1", Some(1)),
            ("+1", Some(1)),
            ("-1.9", Some(-1)),
            ("1.", Some(1)),
            (".5", Some(0)),
            ("1.25e1", Some(12)),
            ("1E+3", Some(1000)),
            ("120e-1", Some(12)),
            ("1e-9", Some(0)),
            ("9223372036854775808", Some(i64::MIN)),
            ("1e19", Some(-8446744073709551616)),
            ("1e64", Some(0)),
            ("1e2000000000", Some(0)),
            ("１２.５e１", Some(125)),
            ("٣", Some(3)),
            ("", None),
            (".", None),
            ("-", None),
            ("+-1", None),
            ("1e", None),
            ("1 ", None),
            ("1.2.3", None),
            ("0x1", None),
            ("1e2147483648", None),
            ("1e-2147483648", None),
            ("𝟏", None),
        ] {
            assert_eq!(parse_long(text), expected, "{text:?}");
        }
    }

    /// 两个工作表的工作簿，各一行表头一行数据。
    fn two_sheet_workbook() -> Vec<u8> {
        let mut workbook = Workbook::new();
        for (name, value) in [("第一页", "a"), ("第二页", "b")] {
            let sheet = workbook.add_worksheet();
            sheet.set_name(name).unwrap();
            sheet.write_string(0, 0, "名称").unwrap();
            sheet.write_string(1, 0, value).unwrap();
        }
        workbook.save_to_buffer().unwrap()
    }

    /// 重新打包：替换或追加条目。
    fn repack(content: &[u8], entries: &[(&str, &[u8])]) -> Vec<u8> {
        use std::io::Write;
        use zip::write::SimpleFileOptions;

        let mut source = zip::ZipArchive::new(Cursor::new(content)).unwrap();
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let options = SimpleFileOptions::default();
        for index in 0..source.len() {
            let mut entry = source.by_index(index).unwrap();
            let name = entry.name().unwrap().into_owned();
            if entries.iter().any(|(replaced, _)| *replaced == name) {
                continue;
            }
            let mut data = Vec::new();
            entry.read_to_end(&mut data).unwrap();
            writer.start_file(name, options).unwrap();
            writer.write_all(&data).unwrap();
        }
        for (name, data) in entries {
            writer.start_file(*name, options).unwrap();
            writer.write_all(data).unwrap();
        }
        writer.finish().unwrap().into_inner()
    }

    /// Java ExcelUtils.read 将错误值保留到 String，转 Long 时整份失败。
    #[test]
    fn error_cells_are_not_blank() {
        for code in ["#N/A", "#DIV/0!"] {
            let xml = format!(
                r#"<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>名称</t></is></c></row><row r="2"><c r="A2" t="e"><v>{code}</v></c></row></sheetData></worksheet>"#
            );
            let content = repack(
                &two_sheet_workbook(),
                &[("xl/worksheets/sheet1.xml", xml.as_bytes())],
            );
            let rows = read_excel(&content).unwrap();
            assert_eq!(rows[0].string("名称").as_deref(), Some(code));
            assert!(rows[0].long("名称").is_err());
        }
    }

    /// 任何一个工作表结构损坏都整体报错，不跳过：calamine 对结束标签不匹配宽松（只读出表头），
    /// `worksheets()` 还会静默丢弃解析失败的工作表。
    #[test]
    fn malformed_sheet_fails_the_whole_read() {
        let content = two_sheet_workbook();
        let rows = read_excel(&content).unwrap();
        assert_eq!(
            rows.iter().map(|row| row.text("名称")).collect::<Vec<_>>(),
            [Some("a"), Some("b")]
        );
        let broken = repack(
            &content,
            &[(
                "xl/worksheets/sheet2.xml",
                r#"<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>名称</t></is></c></c></sheetData></worksheet>"#.as_bytes(),
            )],
        );
        let error = read_excel(&broken).unwrap_err();
        assert!(error.to_string().contains("sheet2.xml"), "{error}");
        // 缺少结束标签同样失败
        let unclosed = repack(
            &content,
            &[(
                "xl/worksheets/sheet2.xml",
                r#"<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>"#.as_bytes(),
            )],
        );
        assert!(read_excel(&unclosed).is_err());
    }

    /// 压缩比与解压总量：按实际解压字节数判断。
    #[test]
    fn zip_bomb_is_rejected() {
        let content = two_sheet_workbook();
        check_package(&content, MAX_UNZIPPED_BYTES).unwrap();
        assert!(check_package(&content, 1024).is_err(), "总量上限");
        let zeros = vec![0_u8; 1024 * 1024];
        let bomb = repack(&content, &[("xl/media/zeros.bin", &zeros)]);
        let error = read_excel(&bomb).unwrap_err();
        assert!(error.to_string().contains("压缩比"), "{error}");
    }

    #[tokio::test]
    async fn blocking_read_matches_sync_read() {
        let rows = read_excel_blocking(two_sheet_workbook()).await.unwrap();
        assert_eq!(rows.len(), 2);
    }
}
