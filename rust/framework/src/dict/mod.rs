//! 字典翻译，对应 Java `DictFrameworkUtils` 与 Excel `DictConvert`。
//!
//! 字典数据由 system 实现 [`DictDataApi`]，server 注入（rust/AGENTS.md 第 2 节）。Java 按字典类型
//! 用 Guava 缓存 1 分钟；这里每次导出、导入按需加载一次所用的字典类型，读到的总是最新数据。
//!
//! 与 Java 一样包含停用的字典项，按排序升序，同值取第一条。

mod api;
mod table;

pub use api::{DictDataApi, DictDataItem, Dicts};
pub use table::DictTable;
