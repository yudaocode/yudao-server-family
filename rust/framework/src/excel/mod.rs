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
//! 文字（去首尾空白）匹配列，跳过空行；按文件头识别 xlsx、xls，其它内容都当 CSV 读（同 Fesod
//! `ExcelTypeEnum#recognitionExcelType`），CSV 只有一张表。任何一个工作表解析失败都整体报错（Java Fesod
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
//!
//! 文件：`writer`（导出）、`reader`（导入与压缩包检查）、`csv`（CSV 解析）。

mod csv;
mod reader;
mod writer;

pub use reader::{ExcelRow, MAX_UNZIPPED_BYTES, read_excel, read_excel_blocking};
pub use writer::{Cell, ExcelFile, ExcelSheet, IntoCell};
