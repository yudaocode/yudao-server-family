//! Excel 导出与导入，对应 Java `ExcelUtils`（Apache Fesod Sheet）。
//!
//! 导出（[`ExcelSheet`] → [`ExcelFile`]）：
//! - 文件是 XLSX，文件名沿用 Java 的 `.xls` 后缀；只有一个 sheet，一行表头；
//! - 表头样式同 Fesod `DefaultStyle`：宋体 14 号加粗、25% 灰实心填充、细边框、水平垂直居中、自动换行；
//!   内容单元格无样式（日期除外）；
//! - 单元格类型：`Long` 写文本（Java `LongStringConverter`，避免精度丢失）、`Integer` 与 `Double` 写数值、
//!   `Boolean` 写布尔、`LocalDateTime` 写日期（数字格式 `yyyy-MM-dd HH:mm:ss`）、`LocalDate` 写日期（数字格式
//!   `yyyy-MM-dd`，Fesod `LocalDateDateConverter`）、`String` 写文本、null 写空单元格；
//! - 列宽同 Java `ColumnWidthMatchStyleStrategy`：表头与各单元格 UTF-8 字节数的最大值加 2，上限 255；
//!   日期按 `LocalDateTime.toString()` 计长度（`LocalDate` 按当天零点，如 `2000-01-02T00:00`），布尔按
//!   `true`/`false`，`Double` 按 `BigDecimal.valueOf(value).toString()`（`Double.toString` 按最短表示近似）。
//!   这几类的单元格类型、格式与列宽对照了 Fesod 2.1.0-incubating 的实际写出（rust/DIFF.md 代码生成一节）；
//! - 响应头 `Content-Disposition: attachment;filename=<URLEncoder 编码>`（空格为 `+`）、
//!   `Content-Type: application/vnd.ms-excel;charset=UTF-8`。整个文件在内存里生成后一次返回，
//!   生成失败时返回 JSON `CommonResult`（前端按 `application/json` 识别失败）。
//!
//! 导入（[`read_excel`]）：读取全部工作表（`SheetType::WorkSheet`），每个工作表第一行为表头，按表头
//! 文字（去首尾空白）匹配列，跳过空行；xls、xlsx 自动识别。任何一个工作表解析失败都整体报错（Java Fesod
//! `doReadAllSync` 同样先读完全部 sheet 才交给业务），调用方在解析成功之后才写库。
//!
//! 生成与解析都是同步 CPU 工作，[`ExcelFile::write`] 与 [`read_excel_blocking`] 放到阻塞线程池执行，
//! 不占用请求的异步工作线程。
//!
//! 压缩包检查（xlsx 等 zip 格式，在 calamine 解析之前逐条目流式解压一遍）：
//! - 按实际解压字节数计量，总量超过 [`MAX_UNZIPPED_BYTES`] 或单个条目解压超过 100 KB 且压缩比超过
//!   100 倍时报错，对应 POI `ZipSecureFile`（最小压缩比 0.01）；Java 只有压缩比检查，总量上限是 Rust 加的；
//! - `.xml`、`.rels` 条目按严格 XML 检查结束标签与嵌套（Java 用 SAX 解析，结束标签不匹配即失败；
//!   calamine 对此宽松，会把坏工作表读成只有表头）。
//!
//! 与 Java 的差异：列宽写入 `<col width>` 时，rust_xlsxwriter 按 Excel 界面习惯加了约 0.71 字符的内边距，
//! POI 直接写入字符数；视觉上相差不到一个字符。

use std::collections::HashMap;
use std::io::Cursor;
use std::sync::Arc;

use axum::http::{HeaderValue, header};
use axum::response::{IntoResponse, Response};
use std::io::Read;

use calamine::{Data, Reader, SheetType, open_workbook_auto_from_rs};
use chrono::{NaiveDate, NaiveDateTime, Timelike};
use rust_xlsxwriter::{Color, Format, FormatAlign, FormatBorder, FormatPattern, Workbook};

use crate::common::exception::{Error, Result};
use crate::common::util::str::trim_space_and_c0_controls;

const MAX_COLUMN_WIDTH: usize = 255;
const DATE_TIME_FORMAT: &str = "yyyy-MM-dd HH:mm:ss";
const DATE_FORMAT: &str = "yyyy-MM-dd";
const CONTENT_TYPE: &str = "application/vnd.ms-excel;charset=UTF-8";

/// 导入文件解压后的总字节上限。
pub const MAX_UNZIPPED_BYTES: u64 = 256 * 1024 * 1024;
/// POI `ZipSecureFile`：条目解压超过这个字节数后才检查压缩比。
const ZIP_GRACE_ENTRY_BYTES: u64 = 100 * 1024;
/// POI `ZipSecureFile.MIN_INFLATE_RATIO = 0.01`：解压后不超过压缩大小的 100 倍。
const ZIP_MAX_INFLATE_RATIO: u64 = 100;

/// 导出的单元格。
#[derive(Debug, Clone, PartialEq)]
pub enum Cell {
    Empty,
    Text(String),
    /// Java `Integer` 等整数（列宽按整数文字）。
    Number(f64),
    /// Java `Double`（列宽按 `BigDecimal.valueOf(value).toString()`）。
    Double(f64),
    Bool(bool),
    DateTime(NaiveDateTime),
    Date(NaiveDate),
}

impl Cell {
    /// 参与列宽计算的 UTF-8 字节数；空单元格不参与。
    fn width(&self) -> Option<usize> {
        match self {
            Cell::Empty => None,
            Cell::Text(text) => Some(text.len()),
            Cell::Number(number) => Some(java_number_string(*number).len()),
            Cell::Double(number) => Some(java_double_decimal_string(*number).len()),
            Cell::Bool(value) => Some(if *value { 4 } else { 5 }),
            Cell::DateTime(value) => Some(java_local_date_time_string(value).len()),
            Cell::Date(value) => {
                Some(java_local_date_time_string(&value.and_time(chrono::NaiveTime::MIN)).len())
            }
        }
    }
}

/// `BigDecimal.valueOf(value).toString()`：`Double.toString` 的文字（1e-3 ≤ |x| < 1e7 时为小数形式，至少一位
/// 小数；其余为科学计数）再按 `BigDecimal#toString` 输出（指数为正或调整后的指数小于 -6 时用 `E+n`/`E-n`）。
/// 有效数字取 Rust 的最短表示，JDK 17 `Double.toString` 个别值会多出位数，只影响列宽。
fn java_double_decimal_string(value: f64) -> String {
    if !value.is_finite() {
        return if value.is_nan() {
            "NaN".to_owned()
        } else if value > 0.0 {
            "Infinity".to_owned()
        } else {
            "-Infinity".to_owned()
        };
    }
    let sign = if value.is_sign_negative() { "-" } else { "" };
    let abs = value.abs();
    if abs == 0.0 || (1e-3..1e7).contains(&abs) {
        let text = abs.to_string();
        let text = if text.contains('.') {
            text
        } else {
            format!("{text}.0")
        };
        return format!("{sign}{text}");
    }
    // 科学计数：最短有效数字 d1.d2…×10^exp，Double.toString 至少写一位小数
    let scientific = format!("{abs:e}");
    let (mantissa, exp) = scientific.split_once('e').unwrap_or((&scientific, "0"));
    let exp: i64 = exp.parse().unwrap_or(0);
    let mut digits: String = mantissa.chars().filter(char::is_ascii_digit).collect();
    if digits.len() == 1 {
        digits.push('0');
    }
    let n = digits.len() as i64;
    let scale = (n - 1) - exp;
    let text = if scale >= 0 && exp >= -6 {
        let scale = scale as usize;
        if digits.len() > scale {
            let (int, frac) = digits.split_at(digits.len() - scale);
            if frac.is_empty() {
                int.to_owned()
            } else {
                format!("{int}.{frac}")
            }
        } else {
            format!("0.{}{digits}", "0".repeat(scale - digits.len()))
        }
    } else {
        let (first, rest) = digits.split_at(1);
        let point = if rest.is_empty() {
            String::new()
        } else {
            format!(".{rest}")
        };
        format!("{first}{point}E{}{exp}", if exp >= 0 { "+" } else { "" })
    };
    format!("{sign}{text}")
}

/// `BigDecimal.toString()` 的常见情形：整数不带小数点。
fn java_number_string(number: f64) -> String {
    if number.fract() == 0.0 && number.abs() < 1e15 {
        format!("{}", number as i64)
    } else {
        number.to_string()
    }
}

/// `LocalDateTime.toString()`：秒与纳秒为 0 时省略，纳秒按 3/6/9 位输出。
fn java_local_date_time_string(value: &NaiveDateTime) -> String {
    let mut text = value.format("%Y-%m-%dT%H:%M").to_string();
    let nanos = value.nanosecond() % 1_000_000_000;
    if value.second() == 0 && nanos == 0 {
        return text;
    }
    text.push_str(&format!(":{:02}", value.second()));
    if nanos == 0 {
        return text;
    }
    if nanos.is_multiple_of(1_000_000) {
        text.push_str(&format!(".{:03}", nanos / 1_000_000));
    } else if nanos.is_multiple_of(1_000) {
        text.push_str(&format!(".{:06}", nanos / 1_000));
    } else {
        text.push_str(&format!(".{nanos:09}"));
    }
    text
}

/// 按 Java 字段类型转成单元格。
pub trait IntoCell {
    fn into_cell(self) -> Cell;
}

impl IntoCell for Cell {
    fn into_cell(self) -> Cell {
        self
    }
}

impl IntoCell for String {
    fn into_cell(self) -> Cell {
        Cell::Text(self)
    }
}

impl IntoCell for &str {
    fn into_cell(self) -> Cell {
        Cell::Text(self.to_owned())
    }
}

/// Java `Long`：文本单元格。
impl IntoCell for i64 {
    fn into_cell(self) -> Cell {
        Cell::Text(self.to_string())
    }
}

macro_rules! integer_cell {
    ($($ty:ty),*) => {$(
        /// Java `Integer`：数值单元格。
        impl IntoCell for $ty {
            fn into_cell(self) -> Cell {
                Cell::Number(f64::from(self))
            }
        }
    )*};
}
integer_cell!(i8, i16, i32);

impl IntoCell for NaiveDateTime {
    fn into_cell(self) -> Cell {
        Cell::DateTime(self)
    }
}

/// Java `LocalDate`：日期单元格（`yyyy-MM-dd`）。
impl IntoCell for NaiveDate {
    fn into_cell(self) -> Cell {
        Cell::Date(self)
    }
}

/// Java `Boolean`：布尔单元格。
impl IntoCell for bool {
    fn into_cell(self) -> Cell {
        Cell::Bool(self)
    }
}

/// Java `Double`：数值单元格。
impl IntoCell for f64 {
    fn into_cell(self) -> Cell {
        Cell::Double(self)
    }
}

impl<T: IntoCell> IntoCell for Option<T> {
    fn into_cell(self) -> Cell {
        self.map_or(Cell::Empty, IntoCell::into_cell)
    }
}

/// 组装一行：`excel_row![a, b, c]`，每项按 [`IntoCell`] 转换。
#[macro_export]
macro_rules! excel_row {
    ($($value:expr),* $(,)?) => {
        vec![$($crate::excel::IntoCell::into_cell($value)),*]
    };
}

/// 一个 sheet 的表头与数据。
pub struct ExcelSheet {
    name: String,
    headers: Vec<&'static str>,
    rows: Vec<Vec<Cell>>,
}

impl ExcelSheet {
    pub fn new(name: &str, headers: &[&'static str]) -> Self {
        Self {
            name: name.to_owned(),
            headers: headers.to_vec(),
            rows: Vec::new(),
        }
    }

    /// 追加一行，列数须与表头一致。
    pub fn push(&mut self, row: Vec<Cell>) {
        debug_assert_eq!(row.len(), self.headers.len(), "列数与表头不一致");
        self.rows.push(row);
    }

    /// 生成 XLSX 字节。单元格超过 32767 字符等写入错误返回系统异常（Java POI 同样抛异常）。
    pub fn to_xlsx(&self) -> Result<Vec<u8>> {
        let header_format = Format::new()
            .set_font_name("宋体")
            .set_font_size(14)
            .set_bold()
            .set_pattern(FormatPattern::Solid)
            .set_background_color(Color::RGB(0xC0_C0_C0))
            .set_border(FormatBorder::Thin)
            .set_align(FormatAlign::Center)
            .set_align(FormatAlign::VerticalCenter)
            .set_text_wrap()
            .set_locked();
        let date_time_format = Format::new().set_num_format(DATE_TIME_FORMAT);
        let date_format = Format::new().set_num_format(DATE_FORMAT);
        let mut workbook = Workbook::new();
        let sheet = workbook.add_worksheet();
        sheet.set_name(&self.name).map_err(Error::internal)?;
        let mut widths = vec![0_usize; self.headers.len()];
        for (col, header) in self.headers.iter().enumerate() {
            sheet
                .write_string_with_format(0, col as u16, *header, &header_format)
                .map_err(Error::internal)?;
            widths[col] = header.len();
        }
        for (index, row) in self.rows.iter().enumerate() {
            let row_no = u32::try_from(index + 1).map_err(Error::internal)?;
            for (col, cell) in row.iter().enumerate() {
                let col_no = col as u16;
                match cell {
                    Cell::Empty => {}
                    Cell::Text(text) => {
                        sheet
                            .write_string(row_no, col_no, text)
                            .map_err(Error::internal)?;
                    }
                    Cell::Number(number) | Cell::Double(number) => {
                        sheet
                            .write_number(row_no, col_no, *number)
                            .map_err(Error::internal)?;
                    }
                    Cell::Bool(value) => {
                        sheet
                            .write_boolean(row_no, col_no, *value)
                            .map_err(Error::internal)?;
                    }
                    Cell::DateTime(value) => {
                        sheet
                            .write_datetime_with_format(row_no, col_no, value, &date_time_format)
                            .map_err(Error::internal)?;
                    }
                    Cell::Date(value) => {
                        sheet
                            .write_datetime_with_format(row_no, col_no, value, &date_format)
                            .map_err(Error::internal)?;
                    }
                }
                if let (Some(width), Some(max)) = (cell.width(), widths.get_mut(col)) {
                    *max = (*max).max(width);
                }
            }
        }
        for (col, width) in widths.into_iter().enumerate() {
            let width = (width + 2).min(MAX_COLUMN_WIDTH);
            sheet
                .set_column_width(col as u16, width as f64)
                .map_err(Error::internal)?;
        }
        workbook.save_to_buffer().map_err(Error::internal)
    }
}

/// 导出的文件，作为 handler 的返回值。
pub struct ExcelFile {
    filename: String,
    content: Vec<u8>,
}

impl ExcelFile {
    /// 对应 `ExcelUtils.write(response, filename, sheetName, head, data)`；在阻塞线程池生成。
    pub async fn write(filename: &str, sheet: ExcelSheet) -> Result<Self> {
        let content = tokio::task::spawn_blocking(move || sheet.to_xlsx())
            .await
            .map_err(Error::internal)??;
        Ok(Self {
            filename: filename.to_owned(),
            content,
        })
    }

    pub fn content(&self) -> &[u8] {
        &self.content
    }
}

/// `URLEncoder.encode(value, UTF-8)`：表单编码，空格为 `+`。
fn url_encode(value: &str) -> String {
    form_urlencoded::byte_serialize(value.as_bytes()).collect()
}

impl IntoResponse for ExcelFile {
    fn into_response(self) -> Response {
        let disposition = format!("attachment;filename={}", url_encode(&self.filename));
        let mut response = self.content.into_response();
        let headers = response.headers_mut();
        if let Ok(value) = HeaderValue::from_str(&disposition) {
            headers.insert(header::CONTENT_DISPOSITION, value);
        }
        headers.insert(header::CONTENT_TYPE, HeaderValue::from_static(CONTENT_TYPE));
        response
    }
}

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
            .filter(|cell| !matches!(cell, Data::Empty | Data::Error(_)))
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

    /// `Long` 字段：文本去空白后解析，数值取整数部分；无法解析时报系统异常
    /// （Java Fesod 抛 `ExcelDataConvertException`，由全局异常处理返回 500）。
    pub fn long(&self, header: &str) -> Result<Option<i64>> {
        match self.cell(header) {
            None => Ok(None),
            Some(Data::Int(value)) => Ok(Some(*value)),
            Some(Data::Float(value)) => Ok(Some(value.trunc() as i64)),
            Some(other) => {
                let text = data_to_string(other);
                let text = text.trim();
                if text.is_empty() {
                    return Ok(None);
                }
                text.parse::<i64>().map(Some).map_err(|_| {
                    Error::internal(format!("Excel 列「{header}」的值({text}) 不能转换为 Long"))
                })
            }
        }
    }
}

fn data_to_string(data: &Data) -> String {
    match data {
        Data::String(text) | Data::DateTimeIso(text) | Data::DurationIso(text) => text.clone(),
        Data::Int(value) => value.to_string(),
        Data::Float(value) => java_number_string(*value),
        Data::Bool(value) => value.to_string(),
        Data::DateTime(value) => java_number_string(value.as_f64()),
        Data::Error(_) | Data::Empty => String::new(),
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

/// 对应 `ExcelUtils.read(file, head)`：读取全部工作表，第一行为表头。文件为空时返回空列表；
/// 无法解析的文件或任何一个工作表解析失败都报系统异常（不跳过坏工作表）。
pub fn read_excel(content: &[u8]) -> Result<Vec<ExcelRow>> {
    if content.is_empty() {
        return Ok(Vec::new());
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
        let columns: HashMap<String, usize> = header
            .iter()
            .enumerate()
            .map(|(index, cell)| (data_to_string(cell).trim().to_owned(), index))
            .filter(|(name, _)| !name.is_empty())
            .collect();
        let columns = Arc::new(columns);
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
    use axum::body::to_bytes;
    use chrono::NaiveDate;

    use super::*;

    fn time(h: u32, m: u32, s: u32, nano: u32) -> NaiveDateTime {
        NaiveDate::from_ymd_opt(2024, 1, 5)
            .unwrap()
            .and_hms_nano_opt(h, m, s, nano)
            .unwrap()
    }

    #[test]
    fn cell_types_follow_java_fields() {
        assert_eq!(1024_i64.into_cell(), Cell::Text("1024".into()));
        assert_eq!(2_i16.into_cell(), Cell::Number(2.0));
        assert_eq!(None::<i32>.into_cell(), Cell::Empty);
        assert_eq!(Some("a").into_cell(), Cell::Text("a".into()));
        let row = excel_row![1_i64, Some(3_i32), None::<String>];
        assert_eq!(
            row,
            vec![Cell::Text("1".into()), Cell::Number(3.0), Cell::Empty]
        );
    }

    #[test]
    fn java_strings_for_width() {
        assert_eq!(
            java_local_date_time_string(&time(10, 0, 0, 0)),
            "2024-01-05T10:00"
        );
        assert_eq!(
            java_local_date_time_string(&time(10, 0, 5, 0)),
            "2024-01-05T10:00:05"
        );
        assert_eq!(
            java_local_date_time_string(&time(10, 0, 5, 120_000_000)),
            "2024-01-05T10:00:05.120"
        );
        assert_eq!(java_number_string(3.0), "3");
        assert_eq!(java_number_string(1.5), "1.5");
        assert_eq!(
            url_encode("API 访问日志.xls"),
            "API+%E8%AE%BF%E9%97%AE%E6%97%A5%E5%BF%97.xls"
        );
    }

    /// 与 Fesod 2.1.0-incubating 实际写出对照（ExcelUtils.write 的注册，生成 RespVO 的七种字段类型，三行：
    /// 全有值、日期为 null、只有编号）：Java 读回的列宽为 18、14、8、8、8、18、21。
    #[test]
    fn generated_resp_cells_match_fesod_widths() {
        let headers = [
            "编号",
            "名称",
            "状态",
            "已付",
            "金额",
            "发货日期",
            "创建时间",
        ];
        let date = NaiveDate::from_ymd_opt(2000, 1, 2).unwrap();
        let rows = [
            excel_row![
                9_007_199_254_740_993_i64,
                "日期订单",
                2_i32,
                true,
                12.5_f64,
                date,
                date.and_hms_opt(3, 4, 5).unwrap()
            ],
            excel_row![
                7_i64,
                "x",
                0_i32,
                false,
                3.0_f64,
                None::<NaiveDate>,
                None::<NaiveDateTime>
            ],
            excel_row![
                8_i64,
                None::<String>,
                None::<i32>,
                None::<bool>,
                None::<f64>,
                None::<NaiveDate>,
                None::<NaiveDateTime>
            ],
        ];
        let widths: Vec<usize> = headers
            .iter()
            .enumerate()
            .map(|(col, header)| {
                rows.iter()
                    .filter_map(|row| row[col].width())
                    .fold(header.len(), usize::max)
                    + 2
            })
            .collect();
        assert_eq!(widths, [18, 14, 8, 8, 8, 18, 21]);
        assert_eq!(rows[0][3], Cell::Bool(true));
        assert_eq!(rows[0][5], Cell::Date(date));
        assert_eq!(rows[0][4], Cell::Double(12.5));
        for (value, text) in [
            (3.0, "3.0"),
            (12.5, "12.5"),
            (0.0, "0.0"),
            (-0.5, "-0.5"),
            (1e7, "1.0E+7"),
            (12_345_678.0, "12345678"),
            (1.5e-5, "0.000015"),
            (1e-7, "1.0E-7"),
        ] {
            assert_eq!(java_double_decimal_string(value), text, "{value}");
        }
        let mut sheet = ExcelSheet::new("数据", &headers);
        for row in rows {
            sheet.push(row);
        }
        assert!(sheet.to_xlsx().unwrap().starts_with(b"PK"));
    }

    #[tokio::test]
    async fn write_then_read_round_trip() {
        let mut sheet = ExcelSheet::new("数据", &["编号", "名称", "排序", "时间", "部门编号"]);
        sheet.push(excel_row![
            1_i64,
            "芋道",
            Some(2_i32),
            Some(time(10, 0, 5, 0)),
            Cell::Number(103.0)
        ]);
        sheet.push(excel_row![
            2_i64,
            None::<String>,
            None::<i32>,
            None::<NaiveDateTime>,
            "7"
        ]);
        let file = ExcelFile::write("岗位 数据.xls", sheet).await.unwrap();
        let rows = read_excel(file.content()).unwrap();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0].string("编号").as_deref(), Some("1"));
        assert_eq!(rows[0].text("名称"), Some("芋道"));
        assert_eq!(rows[0].string("排序").as_deref(), Some("2"));
        assert_eq!(rows[0].text("排序"), None);
        assert_eq!(rows[0].long("部门编号").unwrap(), Some(103));
        assert_eq!(rows[1].string("名称"), None);
        assert_eq!(rows[1].long("部门编号").unwrap(), Some(7));
        assert_eq!(rows[1].long("不存在").unwrap(), None);

        let response = file.into_response();
        assert_eq!(
            response.headers()[header::CONTENT_DISPOSITION],
            "attachment;filename=%E5%B2%97%E4%BD%8D+%E6%95%B0%E6%8D%AE.xls"
        );
        assert_eq!(response.headers()[header::CONTENT_TYPE], CONTENT_TYPE);
        let body = to_bytes(response.into_body(), usize::MAX).await.unwrap();
        assert!(body.starts_with(b"PK"), "XLSX 是 zip");
    }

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
        assert!(read_excel(b"not an excel file").is_err());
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

    #[test]
    fn oversized_cell_is_an_error() {
        let mut sheet = ExcelSheet::new("数据", &["内容"]);
        sheet.push(excel_row!["x".repeat(32_768)]);
        assert!(sheet.to_xlsx().is_err());
    }
}
