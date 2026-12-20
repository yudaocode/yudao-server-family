//! 模板里的表、字段对象（Java `CodegenTableDO`、`CodegenColumnDO`）与 `CodegenHelper`。

use std::any::Any;
use std::rc::Rc;

use serde::Deserialize;

use crate::codegen::engine::velocity::{Object, Value, same_object};

/// 表定义，字段对应 `CodegenTableDO`。
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct TableData {
    pub id: Option<i64>,
    pub data_source_config_id: Option<i64>,
    pub scene: Option<i32>,
    pub table_name: Option<String>,
    pub table_comment: Option<String>,
    pub remark: Option<String>,
    pub module_name: Option<String>,
    pub business_name: Option<String>,
    pub class_name: Option<String>,
    pub class_comment: Option<String>,
    pub author: Option<String>,
    pub template_type: Option<i32>,
    pub front_type: Option<i32>,
    pub parent_menu_id: Option<i64>,
    pub master_table_id: Option<i64>,
    pub sub_join_column_id: Option<i64>,
    pub sub_join_many: Option<bool>,
    pub tree_parent_column_id: Option<i64>,
    pub tree_name_column_id: Option<i64>,
}

/// 字段定义，字段对应 `CodegenColumnDO`。
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ColumnData {
    pub id: Option<i64>,
    pub table_id: Option<i64>,
    pub column_name: Option<String>,
    pub data_type: Option<String>,
    pub column_comment: Option<String>,
    pub nullable: Option<bool>,
    pub primary_key: Option<bool>,
    pub ordinal_position: Option<i32>,
    pub java_type: Option<String>,
    pub java_field: Option<String>,
    pub dict_type: Option<String>,
    pub example: Option<String>,
    pub create_operation: Option<bool>,
    pub update_operation: Option<bool>,
    pub list_operation: Option<bool>,
    pub list_operation_condition: Option<String>,
    pub list_operation_result: Option<bool>,
    pub html_type: Option<String>,
}

fn int(value: Option<i32>) -> Value {
    Value::opt_int(value.map(i64::from))
}

impl Object for TableData {
    fn property(&self, name: &str) -> Option<Value> {
        Some(match name {
            "id" => Value::opt_int(self.id),
            "dataSourceConfigId" => Value::opt_int(self.data_source_config_id),
            "scene" => int(self.scene),
            "tableName" => Value::opt_str(self.table_name.as_deref()),
            "tableComment" => Value::opt_str(self.table_comment.as_deref()),
            "remark" => Value::opt_str(self.remark.as_deref()),
            "moduleName" => Value::opt_str(self.module_name.as_deref()),
            "businessName" => Value::opt_str(self.business_name.as_deref()),
            "className" => Value::opt_str(self.class_name.as_deref()),
            "classComment" => Value::opt_str(self.class_comment.as_deref()),
            "author" => Value::opt_str(self.author.as_deref()),
            "templateType" => int(self.template_type),
            "frontType" => int(self.front_type),
            "parentMenuId" => Value::opt_int(self.parent_menu_id),
            "masterTableId" => Value::opt_int(self.master_table_id),
            "subJoinColumnId" => Value::opt_int(self.sub_join_column_id),
            "subJoinMany" => Value::opt_bool(self.sub_join_many),
            "treeParentColumnId" => Value::opt_int(self.tree_parent_column_id),
            "treeNameColumnId" => Value::opt_int(self.tree_name_column_id),
            "creator" | "createTime" | "updater" | "updateTime" | "deleted" => Value::Null,
            _ => return None,
        })
    }

    fn to_java_string(&self) -> String {
        format!("CodegenTableDO(id={:?})", self.id)
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

impl Object for ColumnData {
    fn property(&self, name: &str) -> Option<Value> {
        Some(match name {
            "id" => Value::opt_int(self.id),
            "tableId" => Value::opt_int(self.table_id),
            "columnName" => Value::opt_str(self.column_name.as_deref()),
            "dataType" => Value::opt_str(self.data_type.as_deref()),
            "columnComment" => Value::opt_str(self.column_comment.as_deref()),
            "nullable" => Value::opt_bool(self.nullable),
            "primaryKey" => Value::opt_bool(self.primary_key),
            "ordinalPosition" => int(self.ordinal_position),
            "javaType" => Value::opt_str(self.java_type.as_deref()),
            "javaField" => Value::opt_str(self.java_field.as_deref()),
            "dictType" => Value::opt_str(self.dict_type.as_deref()),
            "example" => Value::opt_str(self.example.as_deref()),
            "createOperation" => Value::opt_bool(self.create_operation),
            "updateOperation" => Value::opt_bool(self.update_operation),
            "listOperation" => Value::opt_bool(self.list_operation),
            "listOperationCondition" => Value::opt_str(self.list_operation_condition.as_deref()),
            "listOperationResult" => Value::opt_bool(self.list_operation_result),
            "htmlType" => Value::opt_str(self.html_type.as_deref()),
            "creator" | "createTime" | "updater" | "updateTime" | "deleted" => Value::Null,
            _ => return None,
        })
    }

    fn to_java_string(&self) -> String {
        format!("CodegenColumnDO(id={:?})", self.id)
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

/// 只有 `name()` 的枚举值（`DbType`）。
pub(crate) struct EnumValue {
    pub name: &'static str,
}

impl Object for EnumValue {
    fn property(&self, _name: &str) -> Option<Value> {
        None
    }

    fn call(&self, name: &str, args: &[Value]) -> Result<Option<Value>, String> {
        Ok((name == "name" && args.is_empty()).then(|| Value::str(self.name)))
    }

    fn to_java_string(&self) -> String {
        self.name.to_owned()
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

/// `CodegenSceneEnum`。
pub(crate) struct SceneValue {
    pub enum_name: &'static str,
    pub scene: i64,
    pub name: &'static str,
    pub base_package: &'static str,
    pub prefix_class: &'static str,
}

/// `CodegenSceneEnum.valueOf(scene)`。
pub(crate) fn scene_of(scene: Option<i32>) -> Option<SceneValue> {
    match scene {
        Some(1) => Some(SceneValue {
            enum_name: "ADMIN",
            scene: 1,
            name: "管理后台",
            base_package: "admin",
            prefix_class: "",
        }),
        Some(2) => Some(SceneValue {
            enum_name: "APP",
            scene: 2,
            name: "用户 APP",
            base_package: "app",
            prefix_class: "App",
        }),
        _ => None,
    }
}

impl Object for SceneValue {
    fn property(&self, name: &str) -> Option<Value> {
        Some(match name {
            "scene" => Value::Int(self.scene),
            "name" => Value::str(self.name),
            "basePackage" => Value::str(self.base_package),
            "prefixClass" => Value::str(self.prefix_class),
            _ => return None,
        })
    }

    fn call(&self, name: &str, args: &[Value]) -> Result<Option<Value>, String> {
        if name == "name" && args.is_empty() {
            return Ok(Some(Value::str(self.enum_name)));
        }
        let getter = match name {
            "getScene" => "scene",
            "getName" => "name",
            "getBasePackage" => "basePackage",
            "getPrefixClass" => "prefixClass",
            _ => return Ok(None),
        };
        Ok(self.property(getter))
    }

    fn to_java_string(&self) -> String {
        self.enum_name.to_owned()
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

const MULTI_DICT_CONVERT: &str = "cn.iocoder.yudao.framework.excel.core.convert.MultiDictConvert";
const JSON_CONVERT: &str = "cn.iocoder.yudao.framework.excel.core.convert.JsonConvert";

/// Java `CodegenHelper`：模板里集合字段、表单组件按需导入等判断。
pub(crate) struct Helper;

fn column(value: &Value) -> Result<&ColumnData, String> {
    value
        .as_obj::<ColumnData>()
        .ok_or_else(|| "参数不是字段".to_owned())
}

fn columns(value: &Value) -> Result<Vec<&ColumnData>, String> {
    match value {
        Value::List(items) => items.iter().map(column).collect(),
        _ => Err("参数不是字段数组".into()),
    }
}

fn column_lists(value: &Value) -> Result<Vec<Vec<&ColumnData>>, String> {
    match value {
        Value::Null => Ok(Vec::new()),
        Value::List(items) => items.iter().map(columns).collect(),
        _ => Err("参数不是字段数组的数组".into()),
    }
}

fn is_true(value: Option<bool>) -> bool {
    value == Some(true)
}

fn not_empty(value: Option<&str>) -> bool {
    value.is_some_and(|value| !value.is_empty())
}

fn is_collection(c: &ColumnData) -> bool {
    c.html_type.as_deref() == Some("checkbox")
        && matches!(c.java_type.as_deref(), Some("String" | "Integer" | "Long"))
}

fn is_form_column(c: &ColumnData) -> bool {
    is_true(c.create_operation) || is_true(c.update_operation)
}

fn has_collection_dict_list_result(cols: &[&ColumnData]) -> bool {
    cols.iter().any(|c| {
        is_true(c.list_operation_result) && not_empty(c.dict_type.as_deref()) && is_collection(c)
    })
}

fn has_collection_form_column(cols: &[&ColumnData]) -> bool {
    cols.iter().any(|c| is_form_column(c) && is_collection(c))
}

fn has_form_date_column(cols: &[&ColumnData]) -> bool {
    cols.iter().any(|c| {
        is_form_column(c)
            && c.java_type.as_deref().is_some_and(|t| {
                ["date", "localdate", "localdatetime"].contains(&t.to_lowercase().as_str())
            })
    })
}

fn excel_converter_class(c: &ColumnData) -> Option<&'static str> {
    if !is_collection(c) {
        return None;
    }
    Some(if not_empty(c.dict_type.as_deref()) {
        MULTI_DICT_CONVERT
    } else {
        JSON_CONVERT
    })
}

fn arg(args: &[Value], index: usize) -> Result<&Value, String> {
    match args.get(index) {
        Some(Value::Null) | None => Err("参数为 null".into()),
        Some(value) => Ok(value),
    }
}

impl Object for Helper {
    fn property(&self, _name: &str) -> Option<Value> {
        None
    }

    fn call(&self, name: &str, args: &[Value]) -> Result<Option<Value>, String> {
        let result = match (name, args.len()) {
            ("isCollection", 1) => Value::Bool(is_collection(column(arg(args, 0)?)?)),
            ("isLongCollection", 1) => {
                let c = column(arg(args, 0)?)?;
                Value::Bool(is_collection(c) && c.java_type.as_deref() == Some("Long"))
            }
            ("hasCollection", 1) => {
                Value::Bool(columns(arg(args, 0)?)?.iter().any(|c| is_collection(c)))
            }
            ("hasCollectionListCondition", 1) => Value::Bool(
                columns(arg(args, 0)?)?
                    .iter()
                    .any(|c| is_true(c.list_operation) && is_collection(c)),
            ),
            ("hasCollectionDictListResult", 1) => {
                Value::Bool(has_collection_dict_list_result(&columns(arg(args, 0)?)?))
            }
            ("hasSubCollectionDictListResult", 1) => Value::Bool(
                column_lists(&args[0])?
                    .iter()
                    .any(|cols| has_collection_dict_list_result(cols)),
            ),
            ("getCollectionFormColumns", 1) => match arg(args, 0)? {
                Value::List(items) => Value::list(
                    items
                        .iter()
                        .filter(|item| {
                            item.as_obj::<ColumnData>()
                                .is_some_and(|c| is_form_column(c) && is_collection(c))
                        })
                        .cloned()
                        .collect(),
                ),
                _ => return Err("参数不是字段数组".into()),
            },
            ("hasCollectionFormColumn", 1) => {
                Value::Bool(has_collection_form_column(&columns(arg(args, 0)?)?))
            }
            ("hasSubCollectionFormColumn", 1) => Value::Bool(
                column_lists(&args[0])?
                    .iter()
                    .any(|cols| has_collection_form_column(cols)),
            ),
            ("getJavaType", 1) => {
                let c = column(arg(args, 0)?)?;
                match (&c.java_type, is_collection(c)) {
                    (Some(java_type), true) => Value::str(format!("List<{java_type}>")),
                    (java_type, _) => Value::opt_str(java_type.as_deref()),
                }
            }
            ("getCollectionTsType", 1) => {
                let c = column(arg(args, 0)?)?;
                Value::str(match c.java_type.as_deref() {
                    Some("String") => "string[]",
                    Some("Long") if is_collection(c) => "(number | string)[]",
                    _ => "number[]",
                })
            }
            ("getExcelConverter", 1) => {
                let c = column(arg(args, 0)?)?;
                Value::opt_str(
                    excel_converter_class(c).map(|class| class.rsplit('.').next().unwrap_or(class)),
                )
            }
            ("getExcelConverterClassNames", 2) => {
                let scene = args[1].to_java_string();
                let mut names: Vec<&str> = columns(arg(args, 0)?)?
                    .into_iter()
                    .filter(|c| match scene.as_str() {
                        "resp" if !args[1].is_null() => is_true(c.list_operation_result),
                        "import" if !args[1].is_null() => is_true(c.create_operation),
                        _ => true,
                    })
                    .filter_map(excel_converter_class)
                    .collect();
                names.sort_unstable();
                names.dedup();
                Value::list(names.into_iter().map(Value::str).collect())
            }
            ("hasFormHtmlType", 2) => {
                let html_type = match &args[1] {
                    Value::Null => None,
                    other => Some(other.to_java_string()),
                };
                Value::Bool(columns(arg(args, 0)?)?.iter().any(|c| {
                    is_form_column(c)
                        && c.html_type == html_type
                        && !(is_true(c.primary_key) && html_type.as_deref() == Some("input"))
                }))
            }
            ("hasFormDict", 1) => Value::Bool(columns(arg(args, 0)?)?.iter().any(|c| {
                is_form_column(c)
                    && not_empty(c.dict_type.as_deref())
                    && matches!(
                        c.html_type.as_deref(),
                        Some("select" | "radio" | "checkbox")
                    )
            })),
            ("hasFormRequiredColumn", 1) => Value::Bool(
                columns(arg(args, 0)?)?
                    .iter()
                    .any(|c| is_form_column(c) && !is_true(c.nullable) && !is_true(c.primary_key)),
            ),
            ("hasFormDateColumn", 1) => Value::Bool(has_form_date_column(&columns(arg(args, 0)?)?)),
            ("hasSubFormDateColumn", 1) => Value::Bool(
                column_lists(&args[0])?
                    .iter()
                    .any(|cols| has_form_date_column(cols)),
            ),
            ("excludeColumn", 2) => {
                let Value::List(items) = arg(args, 0)? else {
                    return Err("参数不是字段数组".into());
                };
                let excluded = match &args[1] {
                    Value::Obj(object) => Some(object.clone()),
                    _ => None,
                };
                Value::list(
                    items
                        .iter()
                        .filter(|item| match (item, &excluded) {
                            (Value::Obj(object), Some(excluded)) => !same_object(object, excluded),
                            _ => true,
                        })
                        .cloned()
                        .collect(),
                )
            }
            _ => return Ok(None),
        };
        Ok(Some(result))
    }

    fn to_java_string(&self) -> String {
        "CodegenHelper".into()
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

/// 把表、字段转成模板对象。字段对象需要保持引用相同（`excludeColumn` 按引用比较），所以统一用 `Rc`。
pub(crate) fn column_values(columns: &[Rc<ColumnData>]) -> Value {
    Value::list(
        columns
            .iter()
            .map(|c| Value::Obj(c.clone() as Rc<dyn Object>))
            .collect(),
    )
}
