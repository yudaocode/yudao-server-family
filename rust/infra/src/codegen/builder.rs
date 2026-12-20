//! 表、字段定义的默认值，对应 Java `CodegenBuilder`。

use super::engine::generator::BASE_DO_FIELDS;
use super::meta::database::{DbField, DbTableInfo};
use super::meta::naming::{
    ends_with_ignore_case, remove_suffix_ignore_case, sanitize_comment, sub_after, sub_before,
    to_camel_case, upper_first,
};
use crate::enums::codegen_template_type;

/// `buildTable` 推导出的表定义（不含数据源、场景、前端类型与作者）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct TableDefault {
    pub table_name: String,
    pub table_comment: String,
    pub module_name: String,
    pub business_name: String,
    pub class_name: String,
    pub class_comment: String,
    pub template_type: i32,
}

/// `buildColumns` 推导出的字段定义（`dictType` 从不推导，插入时取库默认值）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct ColumnDefault {
    pub column_name: String,
    pub data_type: String,
    pub column_comment: String,
    pub nullable: bool,
    pub primary_key: bool,
    pub ordinal_position: i32,
    pub java_type: String,
    pub java_field: String,
    pub example: Option<String>,
    pub create_operation: bool,
    pub update_operation: bool,
    pub list_operation: bool,
    pub list_operation_condition: String,
    pub list_operation_result: bool,
    pub html_type: String,
}

/// `initTableDefault`：以 `system_dept` 为例，模块 `system`、业务 `dept`、类名 `Dept`。
pub(crate) fn build_table(table: &DbTableInfo) -> TableDefault {
    let name = table.name.to_lowercase();
    let after = sub_after(&name, '_');
    TableDefault {
        table_name: table.name.clone(),
        table_comment: table.comment.clone(),
        module_name: sub_before(&name, '_').to_lowercase(),
        business_name: to_camel_case(&after).to_lowercase(),
        class_name: upper_first(&to_camel_case(&after)),
        class_comment: remove_suffix_ignore_case(&sanitize_comment(&table.comment), "表"),
        template_type: codegen_template_type::ONE,
    }
}

/// `buildColumns`：排序从 1 开始。
pub(crate) fn build_columns(fields: &[DbField]) -> Vec<ColumnDefault> {
    fields
        .iter()
        .enumerate()
        .map(|(index, field)| build_column(field, index as i32 + 1))
        .collect()
}

fn build_column(field: &DbField, ordinal_position: i32) -> ColumnDefault {
    let java_type = match field.java_type {
        "Byte" => "Integer",
        other => other,
    };
    let java_field = field.property_name.as_str();
    let primary_key = field.key_flag;
    let in_base = BASE_DO_FIELDS.contains(&java_field);
    // CREATE_EXCLUDE = {id} ∪ BASE；UPDATE_EXCLUDE = BASE；LIST_EXCLUDE = {id} ∪ BASE − {createTime}；
    // LIST_RESULT_EXCLUDE = BASE − {createTime}
    let create_operation = !(java_field == "id" || in_base) && !primary_key;
    let update_operation = !in_base || primary_key;
    let list_operation =
        !(java_field == "id" || (in_base && java_field != "createTime")) && !primary_key;
    let list_operation_result = !(in_base && java_field != "createTime");
    let list_operation_condition = if ends_with_ignore_case(java_field, "name") {
        "LIKE"
    } else if ends_with_ignore_case(java_field, "time") || ends_with_ignore_case(java_field, "date")
    {
        "BETWEEN"
    } else {
        "="
    };
    ColumnDefault {
        column_name: field.name.clone(),
        data_type: field.jdbc_type.to_owned(),
        column_comment: sanitize_comment(&field.comment),
        nullable: field.nullable,
        primary_key,
        ordinal_position,
        java_type: java_type.to_owned(),
        java_field: java_field.to_owned(),
        example: example(java_field, &field.name),
        create_operation,
        update_operation,
        list_operation,
        list_operation_condition: list_operation_condition.to_owned(),
        list_operation_result,
        html_type: html_type(java_field, java_type).to_owned(),
    }
}

/// `processColumnUI`：先按属性名后缀，再按 Java 类型覆盖，兜底 `input`。
fn html_type(java_field: &str, java_type: &str) -> &'static str {
    const MAPPINGS: [(&str, &str); 10] = [
        ("status", "radio"),
        ("sex", "radio"),
        ("type", "select"),
        ("image", "imageUpload"),
        ("file", "fileUpload"),
        ("content", "editor"),
        ("description", "editor"),
        ("demo", "editor"),
        ("time", "datetime"),
        ("date", "datetime"),
    ];
    match java_type {
        "Boolean" => "radio",
        "LocalDateTime" => "datetime",
        _ => MAPPINGS
            .iter()
            .find(|(suffix, _)| ends_with_ignore_case(java_field, suffix))
            .map_or("input", |(_, html_type)| html_type),
    }
}

fn random_element(list: &[&str]) -> String {
    list[rand::random_range(0..list.len())].to_owned()
}

/// `processColumnExample`：按属性名、列名后缀给出示例值。
fn example(java_field: &str, column_name: &str) -> Option<String> {
    let field_ends = |suffixes: &[&str]| {
        suffixes
            .iter()
            .any(|suffix| ends_with_ignore_case(java_field, suffix))
    };
    let column_ends = |suffixes: &[&str]| {
        suffixes
            .iter()
            .any(|suffix| ends_with_ignore_case(column_name, suffix))
    };
    if field_ends(&["id", "price", "count"]) {
        // hutool `randomInt(1, Short.MAX_VALUE)`：[1, 32767)
        return Some(rand::random_range(1..i32::from(i16::MAX)).to_string());
    }
    if field_ends(&["name"]) {
        return Some(random_element(&["张三", "李四", "王五", "赵六", "芋艿"]));
    }
    if field_ends(&["status", "type"]) {
        return Some(random_element(&["1", "2"]));
    }
    if column_ends(&["url"]) {
        return Some("https://www.iocoder.cn".to_owned());
    }
    if column_ends(&["reason"]) {
        return Some(random_element(&["不喜欢", "不对", "不好", "不香"]));
    }
    if column_ends(&["description", "memo", "remark"]) {
        return Some(random_element(&["你猜", "随便", "你说的对"]));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn field(name: &str, property: &str, java_type: &'static str, key: bool) -> DbField {
        DbField {
            name: name.into(),
            jdbc_type: "VARCHAR",
            java_type,
            property_name: property.into(),
            nullable: true,
            key_flag: key,
            comment: "说明\"引号'".into(),
        }
    }

    #[test]
    fn table_defaults() {
        let table = |name: &str, comment: &str| {
            build_table(&DbTableInfo {
                name: name.into(),
                comment: comment.into(),
                have_primary_key: true,
                fields: Vec::new(),
            })
        };
        let t = table("system_dict_type", "字典类型表");
        assert_eq!(
            (
                t.module_name.as_str(),
                t.business_name.as_str(),
                t.class_name.as_str()
            ),
            ("system", "dicttype", "DictType")
        );
        assert_eq!(t.class_comment, "字典类型");
        let t = table("yudao_demo01_contact", "示例\"联系人\"表");
        assert_eq!(
            (
                t.module_name.as_str(),
                t.business_name.as_str(),
                t.class_name.as_str()
            ),
            ("yudao", "demo01contact", "Demo01Contact")
        );
        assert_eq!(t.class_comment, "示例“联系人“");
        assert_eq!(t.table_comment, "示例\"联系人\"表");
        let t = table("Probe_Upper", "大写");
        assert_eq!(
            (
                t.module_name.as_str(),
                t.business_name.as_str(),
                t.class_name.as_str()
            ),
            ("probe", "upper", "Upper")
        );
        let t = table("single", "");
        assert_eq!(
            (
                t.module_name.as_str(),
                t.business_name.as_str(),
                t.class_name.as_str()
            ),
            ("single", "", "")
        );
    }

    #[test]
    fn column_defaults() {
        let columns = build_columns(&[
            field("id", "id", "Long", true),
            field("user_name", "userName", "String", false),
            field("status", "status", "Byte", false),
            field("create_time", "createTime", "LocalDateTime", false),
            field("updater", "updater", "String", false),
            field("is_ok", "isOk", "Boolean", false),
            field("avatar_url", "avatarUrl", "String", false),
            field("birth_date", "birthDate", "LocalDate", false),
        ]);
        let ops = |c: &ColumnDefault| {
            (
                c.create_operation,
                c.update_operation,
                c.list_operation,
                c.list_operation_result,
            )
        };
        assert_eq!(columns[0].ordinal_position, 1);
        assert_eq!(ops(&columns[0]), (false, true, false, true));
        assert_eq!(columns[0].html_type, "input");
        assert_eq!(ops(&columns[1]), (true, true, true, true));
        assert_eq!(columns[1].list_operation_condition, "LIKE");
        assert!(
            ["张三", "李四", "王五", "赵六", "芋艿"]
                .contains(&columns[1].example.as_deref().unwrap())
        );
        assert_eq!(columns[2].java_type, "Integer");
        assert_eq!(columns[2].html_type, "radio");
        assert!(["1", "2"].contains(&columns[2].example.as_deref().unwrap()));
        assert_eq!(ops(&columns[3]), (false, false, true, true));
        assert_eq!(columns[3].list_operation_condition, "BETWEEN");
        assert_eq!(columns[3].html_type, "datetime");
        assert_eq!(ops(&columns[4]), (false, false, false, false));
        assert_eq!(columns[5].html_type, "radio");
        assert_eq!(
            columns[6].example.as_deref(),
            Some("https://www.iocoder.cn")
        );
        assert_eq!(columns[7].html_type, "datetime");
        assert_eq!(columns[7].list_operation_condition, "BETWEEN");
        assert_eq!(columns[7].ordinal_position, 8);
        assert_eq!(columns[7].column_comment, "说明“引号‘");
        let id: i32 = columns[0].example.as_deref().unwrap().parse().unwrap();
        assert!((1..32767).contains(&id));
    }
}
