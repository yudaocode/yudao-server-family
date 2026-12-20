//! 已加载的字典与 value ↔ label 转换，对应 Java `DictFrameworkUtils` 与 Excel `DictConvert`。

use std::collections::HashMap;
use std::fmt::Display;

use super::api::DictDataItem;
use crate::excel::Cell;

/// 已加载的字典：value ↔ label。
#[derive(Debug, Default)]
pub struct DictTable {
    by_type: HashMap<String, Vec<(String, String)>>,
}

impl DictTable {
    pub fn new(items: Vec<DictDataItem>) -> Self {
        let mut by_type: HashMap<String, Vec<(String, String)>> = HashMap::new();
        for item in items {
            by_type
                .entry(item.dict_type)
                .or_default()
                .push((item.value, item.label));
        }
        Self { by_type }
    }

    fn entries(&self, dict_type: &str) -> &[(String, String)] {
        self.by_type.get(dict_type).map_or(&[], Vec::as_slice)
    }

    /// `DictFrameworkUtils.parseDictDataLabel`：找不到时为 `None`。
    pub fn label(&self, dict_type: &str, value: &str) -> Option<&str> {
        self.entries(dict_type)
            .iter()
            .find(|(v, _)| v == value)
            .map(|(_, label)| label.as_str())
    }

    /// `DictFrameworkUtils.parseDictDataValue`：按 label 精确匹配，找不到时为 `None`。
    pub fn value(&self, dict_type: &str, label: &str) -> Option<&str> {
        self.entries(dict_type)
            .iter()
            .find(|(_, l)| l == label)
            .map(|(value, _)| value.as_str())
    }

    /// `DictConvert#convertToExcelData`：null 为空单元格；按 `String.valueOf(value)` 找 label，
    /// 找不到时写空串并记错误日志。
    pub fn cell<T: Display>(&self, dict_type: &str, value: Option<T>) -> Cell {
        let Some(value) = value else {
            return Cell::Empty;
        };
        let value = value.to_string();
        match self.label(dict_type, &value) {
            Some(label) => Cell::Text(label.to_owned()),
            None => {
                tracing::error!("[convertToExcelData][type({dict_type}) 转换不了 label({value})]");
                Cell::Text(String::new())
            }
        }
    }

    /// `DictConvert#convertToJavaData` 后转 `Integer`：按 label 找 value；找不到或不是整数时为
    /// `None`（Java 只记错误日志，字段为 null）。
    pub fn parse_i32(&self, dict_type: &str, label: Option<&str>) -> Option<i32> {
        let label = label?;
        match self.value(dict_type, label) {
            Some(value) => value.trim().parse().ok(),
            None => {
                tracing::error!("[convertToJavaData][type({dict_type}) 解析不掉 label({label})]");
                None
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(dict_type: &str, value: &str, label: &str) -> DictDataItem {
        DictDataItem {
            dict_type: dict_type.into(),
            value: value.into(),
            label: label.into(),
        }
    }

    #[test]
    fn label_and_value_lookup() {
        let table = DictTable::new(vec![
            item("common_status", "0", "开启"),
            item("common_status", "1", "关闭"),
            item("common_status", "1", "重复的值取第一条"),
            item("infra_boolean_string", "true", "是"),
        ]);
        assert_eq!(
            table.cell("common_status", Some(1)),
            Cell::Text("关闭".into())
        );
        assert_eq!(
            table.cell("common_status", Some(9)),
            Cell::Text(String::new())
        );
        assert_eq!(table.cell::<i32>("common_status", None), Cell::Empty);
        assert_eq!(
            table.cell("infra_boolean_string", Some(true)),
            Cell::Text("是".into())
        );
        assert_eq!(table.parse_i32("common_status", Some("开启")), Some(0));
        assert_eq!(table.parse_i32("common_status", Some("未知")), None);
        assert_eq!(table.parse_i32("common_status", None), None);
        assert_eq!(table.label("no_such_type", "0"), None);
    }
}
