//! Excel 导出：单元格、sheet 与文件响应，对应 Java `ExcelUtils#write`。

use axum::http::{HeaderValue, header};
use axum::response::{IntoResponse, Response};
use chrono::{NaiveDate, NaiveDateTime, Timelike};
use rust_xlsxwriter::{Color, Format, FormatAlign, FormatBorder, FormatPattern, Workbook};

use crate::common::exception::{Error, Result};

const MAX_COLUMN_WIDTH: usize = 255;

const DATE_TIME_FORMAT: &str = r"yyyy\-mm\-dd\ hh:mm:ss";

const DATE_FORMAT: &str = "yyyy-MM-dd";

const CONTENT_TYPE: &str = "application/vnd.ms-excel;charset=UTF-8";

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
    // BigDecimal 没有负零：`Double.toString(-0.0)` 为 `-0.0`，转成 BigDecimal 后输出 `0.0`
    let sign = if value.is_sign_negative() && value != 0.0 {
        "-"
    } else {
        ""
    };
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
pub(super) fn java_number_string(number: f64) -> String {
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
        let mut empty_text = None;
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
                        let text = if text.is_empty() {
                            empty_text
                                .get_or_insert_with(|| uuid::Uuid::new_v4().simple().to_string())
                                .as_str()
                        } else {
                            text
                        };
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
        let data = workbook.save_to_buffer().map_err(Error::internal)?;
        match empty_text {
            Some(key) => write_empty_text(data, &key),
            None => Ok(data),
        }
    }
}

/// rust_xlsxwriter 跳过空字符串，带格式时写成空白单元格。POI 需要区分 null（无单元格）和
/// 空串（共享字符串）。只在存在空串时替换这一条共享字符串，其余 ZIP 条目原样复制。
fn write_empty_text(data: Vec<u8>, key: &str) -> Result<Vec<u8>> {
    use std::io::{Cursor, Read, Write};
    use zip::{ZipArchive, ZipWriter, write::SimpleFileOptions};
    const STRINGS: &str = "xl/sharedStrings.xml";
    let mut archive = ZipArchive::new(Cursor::new(data)).map_err(Error::internal)?;
    let mut xml = String::new();
    archive
        .by_name(STRINGS)
        .map_err(Error::internal)?
        .read_to_string(&mut xml)
        .map_err(Error::internal)?;
    let entry = format!("<t>{key}</t>");
    let at = xml
        .find(&entry)
        .ok_or_else(|| Error::internal("Excel 共享字符串表缺少空串项"))?;
    xml.replace_range(at..at + entry.len(), "<t></t>");
    let mut writer = ZipWriter::new(Cursor::new(Vec::new()));
    for index in 0..archive.len() {
        let file = archive.by_index_raw(index).map_err(Error::internal)?;
        if file.name_raw() != STRINGS.as_bytes() {
            writer.raw_copy_file(file).map_err(Error::internal)?;
        }
    }
    writer
        .start_file(STRINGS, SimpleFileOptions::default())
        .map_err(Error::internal)?;
    writer.write_all(xml.as_bytes()).map_err(Error::internal)?;
    Ok(writer.finish().map_err(Error::internal)?.into_inner())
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

#[cfg(test)]
mod tests {
    use axum::body::to_bytes;
    use chrono::NaiveDate;

    use super::*;
    use crate::excel::read_excel;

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
            (-0.0, "0.0"),
            (-0.5, "-0.5"),
            (1e7, "1.0E+7"),
            (12_345_678.0, "12345678"),
            (1.5e-5, "0.000015"),
            (1e-7, "1.0E-7"),
        ] {
            assert_eq!(java_double_decimal_string(value), text, "{value}");
        }
        // 负零的列宽同 BigDecimal 的 `0.0`
        assert_eq!(Cell::Double(-0.0).width(), Some(3));
        let mut sheet = ExcelSheet::new("数据", &headers);
        for row in rows {
            sheet.push(row);
        }
        assert!(sheet.to_xlsx().unwrap().starts_with(b"PK"));
    }

    #[test]
    fn empty_text_is_distinct_from_null_and_dates_use_poi_format() {
        use std::io::{Cursor, Read};
        let mut sheet = ExcelSheet::new("数据", &["部门", "邮箱", "手机", "登录时间"]);
        sheet.push(excel_row![None::<String>, "", "", time(8, 30, 0, 0)]);
        let bytes = sheet.to_xlsx().unwrap();
        let mut zip = zip::ZipArchive::new(Cursor::new(bytes)).unwrap();
        let mut xml = |name: &str| {
            let mut buf = String::new();
            zip.by_name(name).unwrap().read_to_string(&mut buf).unwrap();
            buf
        };
        let row = xml("xl/worksheets/sheet1.xml");
        assert!(!row.contains("r=\"A2\""));
        assert!(
            row.contains("r=\"B2\" t=\"s\"") && row.contains("r=\"C2\" t=\"s\""),
            "{row}"
        );
        assert_eq!(xml("xl/sharedStrings.xml").matches("<t></t>").count(), 1);
        assert!(xml("xl/styles.xml").contains(r#"formatCode="yyyy\-mm\-dd\ hh:mm:ss""#));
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
    fn oversized_cell_is_an_error() {
        let mut sheet = ExcelSheet::new("数据", &["内容"]);
        sheet.push(excel_row!["x".repeat(32_768)]);
        assert!(sheet.to_xlsx().is_err());
    }
}
