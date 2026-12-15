//! Rust 原生后端（`codegen/rust/*.vm`）的模板数据：模板里的 `$rust`。
//!
//! 按 rust/AGENTS.md 第 3～6 节生成 `rust/<模块>/src/<业务>/` 下的 `mod.rs`、`handler.rs`、`dto.rs`、
//! `service.rs`、`repo.rs`，`rust/<模块>/src/entity/<业务>.rs`，以及待手工并入 `error_code.rs` 的
//! `error_code_手动操作.rs`：Axum + SeaORM 的单表增删改查与分页，路由、权限码、校验与 Java 模板
//! （`controller.vm`、`saveReqVO.vm`、`pageReqVO.vm`、`serviceImpl.vm`、`mapper.vm`）一致，参数先绑定、
//! 校验再判权限码（`Authorize`）。
//!
//! 租户、逻辑删除与审计字段按表实际有的列生成：有 `tenant_id` 时按租户隔离，有 `deleted` 时逻辑删除（否则
//! 物理删除），`creator`、`create_time`、`updater`、`update_time` 有哪列写哪列；主键可以不叫 `id`，接口参数
//! 仍是 `id`、`ids`，排序按主键倒序。Java 生成的 DO 一律继承 `BaseDO`、由租户拦截器追加 `tenant_id`、Mapper
//! 按 `getId` 排序，缺这些列或主键不叫 `id` 的表在 Java 侧执行或编译失败，差异见 rust/DIFF.md。
//!
//! 只覆盖已确认的单表范围，[`build`] 返回不支持的原因时引擎照旧输出 Java 后端文件：
//! - 管理后台场景、单表模板（`templateType = 1`）；模块名、业务名是 Rust 模块名；
//! - 只有一个主键列，且为 `BIGINT`（Java `Long`）；
//! - 字段类型：`String`；`Integer`（`INTEGER`、`TINYINT`、`SMALLINT`）；`Short`（`TINYINT`、`SMALLINT`）；
//!   `Long`（`BIGINT`）；`Boolean`（`BIT`、`BOOLEAN`）；`Double`（`DOUBLE`、`FLOAT`）；`LocalDateTime`（`TIMESTAMP`）；
//!   `LocalDate`（`DATE`）。`BigDecimal`、`LocalTime`、`byte[]`、`REAL`、集合字段（多选框）等不在范围；
//! - 查询条件：`BETWEEN` 只用于日期、日期时间字段，`LIKE` 只用于字符串字段。
//!
//! 不生成 Java 的导出 Excel（`/export-excel`）与导入（`importEnable`）接口。

use std::any::Any;
use std::collections::HashSet;
use std::rc::Rc;

use super::model::{ColumnData, SceneValue, TableData};
use super::naming::to_underline_case;
use super::velocity::{Object, Value};

/// 字段在 Rust 里的类型。
#[derive(Clone, Copy, PartialEq, Eq)]
enum Kind {
    Str,
    /// `TINYINT`、`SMALLINT` 列：entity 为 `i16`，DTO 为 `i32`，写入前检查范围。
    Small,
    Int,
    Long,
    Bool,
    Double,
    DateTime,
    Date,
}

impl Kind {
    fn of(column: &ColumnData) -> Option<Self> {
        let data_type = column.data_type.as_deref().unwrap_or_default();
        Some(match (column.java_type.as_deref()?, data_type) {
            ("String", _) => Kind::Str,
            ("Integer", "INTEGER") => Kind::Int,
            ("Integer" | "Short", "TINYINT" | "SMALLINT") => Kind::Small,
            ("Long", "BIGINT") => Kind::Long,
            ("Boolean", "BIT" | "BOOLEAN") => Kind::Bool,
            ("Double", "DOUBLE" | "FLOAT") => Kind::Double,
            ("LocalDateTime", "TIMESTAMP") => Kind::DateTime,
            ("LocalDate", "DATE") => Kind::Date,
            _ => return None,
        })
    }

    fn entity_type(self) -> &'static str {
        match self {
            Kind::Str => "String",
            Kind::Small => "i16",
            Kind::Int => "i32",
            Kind::Long => "i64",
            Kind::Bool => "bool",
            Kind::Double => "f64",
            Kind::DateTime => "DateTime",
            Kind::Date => "Date",
        }
    }

    /// 请求 DTO 的类型（外层再包 `Option`）。
    fn request_type(self) -> &'static str {
        match self {
            Kind::Str => "String",
            Kind::Small | Kind::Int => "i32",
            Kind::Long => "i64",
            Kind::Bool => "bool",
            Kind::Double => "f64",
            Kind::DateTime => "JsonDateTime",
            Kind::Date => "JsonDate",
        }
    }

    /// 请求值 `v` 转成 entity 的值。
    fn to_entity(self) -> &'static str {
        match self {
            Kind::Small => "narrow(v)?",
            Kind::DateTime | Kind::Date => "v.0",
            _ => "v",
        }
    }

    fn response_type(self) -> &'static str {
        match self {
            Kind::Str => "String",
            Kind::Small | Kind::Int => "i32",
            Kind::Long => "JsonLong",
            Kind::Bool => "bool",
            Kind::Double => "f64",
            Kind::DateTime => "JsonDateTime",
            Kind::Date => "JsonDate",
        }
    }

    /// entity 的值转成响应值的函数（`None` 为原样）。
    fn to_response(self) -> Option<&'static str> {
        match self {
            Kind::Small => Some("i32::from"),
            Kind::Long => Some("JsonLong"),
            Kind::DateTime => Some("JsonDateTime"),
            Kind::Date => Some("JsonDate"),
            _ => None,
        }
    }
}

/// Rust 关键字（含保留字）：字段名撞上时写成 `r#`。
const KEYWORDS: &[&str] = &[
    "as", "async", "await", "break", "const", "continue", "dyn", "else", "enum", "extern", "false",
    "fn", "for", "gen", "if", "impl", "in", "let", "loop", "match", "mod", "move", "mut", "pub",
    "ref", "return", "static", "struct", "trait", "true", "type", "unsafe", "use", "where",
    "while", "abstract", "become", "box", "do", "final", "macro", "override", "priv", "try",
    "typeof", "unsized", "virtual", "yield",
];

/// 不能写成原始标识符的关键字。
const RESERVED: &[&str] = &["self", "super", "crate"];

/// 小写字母开头，只含小写字母、数字与下划线。
fn is_snake(text: &str) -> bool {
    text.bytes().next().is_some_and(|b| b.is_ascii_lowercase())
        && text
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}

/// 字段名对应的 Rust 标识符（关键字加 `r#`）。
fn field_ident(name: &str) -> Option<String> {
    if !is_snake(name) || RESERVED.contains(&name) {
        return None;
    }
    Some(if KEYWORDS.contains(&name) {
        format!("r#{name}")
    } else {
        name.to_owned()
    })
}

/// 模块名：不能是关键字。
fn is_module_name(name: &str) -> bool {
    is_snake(name) && !KEYWORDS.contains(&name) && !RESERVED.contains(&name)
}

/// 下划线分隔的单词首字母大写后拼接（SeaORM `DeriveEntityModel` 的列枚举名、serde 的 `camelCase` 用同一规则）。
fn camel(var: &str, upper_first: bool) -> String {
    let mut out = String::new();
    let mut upper = upper_first;
    for ch in var.chars() {
        if ch == '_' {
            upper = true;
        } else if upper {
            out.push(ch.to_ascii_uppercase());
            upper = false;
        } else {
            out.push(ch);
        }
    }
    out
}

/// Rust 字符串字面量。
fn literal(text: &str) -> String {
    format!("{text:?}")
}

/// 文档注释里的一行文字。
fn one_line(text: Option<&str>) -> String {
    text.unwrap_or_default()
        .replace(['\r', '\n'], " ")
        .trim()
        .to_owned()
}

/// 模板里的一个字段。
struct RustColumn {
    field: String,
    variant: String,
    comment: String,
    entity_type: String,
    /// `#[sea_orm(...)]`，不需要时为空。
    attr: Option<String>,
    /// Java 字段名与 serde `camelCase` 的结果不同时显式改名。
    rename: Option<String>,
    request_type: String,
    request_attr: Option<String>,
    response_type: String,
    response_value: String,
    query_type: Option<String>,
    query_parse: Option<String>,
    condition: Option<String>,
}

impl Object for RustColumn {
    fn property(&self, name: &str) -> Option<Value> {
        let opt = |value: &Option<String>| Value::opt_str(value.as_deref());
        Some(match name {
            "field" => Value::str(&self.field),
            "variant" => Value::str(&self.variant),
            "comment" => Value::str(&self.comment),
            "entityType" => Value::str(&self.entity_type),
            "attr" => opt(&self.attr),
            "rename" => opt(&self.rename),
            "requestType" => Value::str(&self.request_type),
            "requestAttr" => opt(&self.request_attr),
            "responseType" => Value::str(&self.response_type),
            "responseValue" => Value::str(&self.response_value),
            "queryType" => opt(&self.query_type),
            "queryParse" => opt(&self.query_parse),
            "condition" => opt(&self.condition),
            _ => return None,
        })
    }

    fn to_java_string(&self) -> String {
        format!("RustColumn({})", self.field)
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

/// 模板里的表（`$rust`）。
pub(crate) struct RustTable {
    props: Vec<(&'static str, Value)>,
}

impl Object for RustTable {
    fn property(&self, name: &str) -> Option<Value> {
        self.props
            .iter()
            .find(|(key, _)| *key == name)
            .map(|(_, value)| value.clone())
    }

    fn to_java_string(&self) -> String {
        "RustTable".into()
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

/// 绑定变量里已推导的名称。
pub(crate) struct Names<'a> {
    pub simple_class_name: &'a str,
    pub permission_prefix: &'a str,
    pub strike_case: &'a str,
    pub delete_batch: bool,
}

/// 租户、逻辑删除与审计列（按列名，不区分大小写）。
const SPECIAL: [&str; 6] = [
    "tenant_id",
    "deleted",
    "creator",
    "create_time",
    "updater",
    "update_time",
];

fn find<'a>(columns: &'a [Rc<ColumnData>], name: &str) -> Option<&'a ColumnData> {
    columns
        .iter()
        .find(|c| {
            c.column_name
                .as_deref()
                .is_some_and(|n| n.eq_ignore_ascii_case(name))
        })
        .map(Rc::as_ref)
}

fn describe(column: &ColumnData) -> String {
    format!(
        "{}（{} / {}）",
        column.column_name.as_deref().unwrap_or_default(),
        column.java_type.as_deref().unwrap_or("null"),
        column.data_type.as_deref().unwrap_or("null")
    )
}

/// 租户、逻辑删除与审计列要求的类型。
fn check_special(columns: &[Rc<ColumnData>]) -> Result<(), String> {
    for name in SPECIAL {
        let Some(column) = find(columns, name) else {
            continue;
        };
        let kind = Kind::of(column);
        let ok = match name {
            "tenant_id" => kind == Some(Kind::Long) && column.nullable != Some(true),
            "deleted" => matches!(
                column.data_type.as_deref(),
                Some("BIT" | "BOOLEAN" | "TINYINT" | "SMALLINT")
            ),
            "creator" | "updater" => kind == Some(Kind::Str),
            _ => kind == Some(Kind::DateTime),
        };
        if !ok {
            return Err(format!(
                "列 {} 不是 Rust 生成支持的审计、租户或逻辑删除列",
                describe(column)
            ));
        }
    }
    Ok(())
}

/// 非 `BETWEEN` 的查询条件，对应 `LambdaQueryWrapperX` 的 `*IfPresent`。
fn condition(kind: Kind, op: &str, field: &str, variant: &str) -> Result<String, String> {
    let method = match op {
        "=" => "eq",
        "!=" => "ne",
        ">" => "gt",
        ">=" => "gte",
        "<" => "lt",
        "<=" => "lte",
        "LIKE" if kind == Kind::Str => "contains",
        _ => return Err(format!("查询条件 {op} 不在 Rust 生成范围")),
    };
    // 字符串：`likeIfPresent` 要求有非空白字符（`StringUtils.hasText`），其它条件跳过空串（`ObjectUtil.isNotEmpty`）
    let filter = match (kind, method) {
        (Kind::Str, "contains") => ".filter(|v| v.chars().any(|c| !c.is_whitespace()))",
        (Kind::Str, _) => ".filter(|v| !v.is_empty())",
        _ => "",
    };
    Ok(format!(
        "if let Some(v) = query.{field}{filter} {{\n        select = select.filter(Column::{variant}.{method}(v));\n    }}"
    ))
}

/// `betweenIfPresent`：两端都有时 `BETWEEN`，只有一端时 `>=` 或 `<=`。
fn range_condition(field: &str, variant: &str) -> String {
    format!(
        "select = match query.{field} {{\n        [Some(begin), Some(end)] => select.filter(Column::{variant}.between(begin, end)),\n        [Some(begin), None] => select.filter(Column::{variant}.gte(begin)),\n        [None, Some(end)] => select.filter(Column::{variant}.lte(end)),\n        [None, None] => select,\n    }};"
    )
}

/// 一个映射到 entity 的字段。
struct Field {
    column: Rc<RustColumn>,
    kind: Kind,
    /// 小写列名。
    name: String,
    nullable: bool,
    primary: bool,
    /// 在新增/修改请求里（Java `createOperation || updateOperation`，主键总在）。
    in_save: bool,
    in_response: bool,
}

#[allow(clippy::too_many_lines)] // 逐列推导各个文件要用的片段，集中一处便于对照
fn field(c: &ColumnData, kind: Kind) -> Result<Field, String> {
    let column = c.column_name.clone().unwrap_or_default();
    let name = column.to_lowercase();
    let primary = c.primary_key == Some(true);
    let special = SPECIAL.contains(&name.as_str());
    let json = c.java_field.clone().unwrap_or_default();
    let var = to_underline_case(&json).to_lowercase();
    let field = field_ident(&var).ok_or_else(|| format!("字段 {json} 不能作为 Rust 标识符"))?;
    if var == "page" {
        return Err("字段名 page 与分页参数冲突".into());
    }
    let variant = camel(&var, true);
    // 主键与 `tenant_id` 总是非空
    let nullable = c.nullable == Some(true) && !primary && name != "tenant_id";
    let mut attr = Vec::new();
    if primary {
        attr.push("primary_key".to_owned());
    }
    if column != var {
        attr.push(format!("column_name = {}", literal(&column)));
    }
    let entity_type = if nullable {
        format!("Option<{}>", kind.entity_type())
    } else {
        kind.entity_type().to_owned()
    };
    let in_save = primary
        || (!special && (c.create_operation == Some(true) || c.update_operation == Some(true)));
    let response_type = if nullable {
        format!("Option<{}>", kind.response_type())
    } else {
        kind.response_type().to_owned()
    };
    let response_value = match (nullable, kind.to_response()) {
        (true, Some(function)) => format!("m.{field}.map({function})"),
        (false, Some(function)) => format!("{function}(m.{field})"),
        (_, None) => format!("m.{field}"),
    };
    // 查询条件、响应字段同 Java：审计列（如默认的 `createTime BETWEEN`）照常参与，只有请求里不带它们
    let (query_type, query_parse, condition) = if c.list_operation == Some(true) {
        let op = c.list_operation_condition.as_deref().unwrap_or("=");
        let property = literal(&json);
        let (ty, parse, cond) = match (op, kind) {
            ("BETWEEN", Kind::Date) => (
                "[Option<NaiveDate>; 2]".to_owned(),
                format!("params.prop_date_range({property})?"),
                range_condition(&field, &variant),
            ),
            ("BETWEEN", Kind::DateTime) => (
                "[Option<NaiveDateTime>; 2]".to_owned(),
                format!("params.prop_datetime_range({property})?"),
                range_condition(&field, &variant),
            ),
            _ => {
                let (ty, parse) = match kind {
                    Kind::Str => ("String", format!("params.prop_string({property})")),
                    Kind::Small if c.java_type.as_deref() == Some("Short") => {
                        ("i16", format!("params.prop_i16({property})?"))
                    }
                    Kind::Small | Kind::Int => ("i32", format!("params.prop_i32({property})?")),
                    Kind::Long => ("i64", format!("params.prop_i64({property})?")),
                    Kind::Bool => ("bool", format!("params.prop_bool({property})?")),
                    Kind::Double => ("f64", format!("params.prop_f64({property})?")),
                    Kind::DateTime => (
                        "NaiveDateTime",
                        format!("params.prop_datetime({property})?"),
                    ),
                    Kind::Date => ("NaiveDate", format!("params.prop_date({property})?")),
                };
                (
                    format!("Option<{ty}>"),
                    parse,
                    condition(kind, op, &field, &variant)?,
                )
            }
        };
        (Some(ty), Some(parse), Some(cond))
    } else {
        (None, None, None)
    };
    let rust = RustColumn {
        rename: (camel(&var, false) != json).then(|| literal(&json)),
        field,
        variant,
        comment: one_line(c.column_comment.as_deref()),
        entity_type,
        attr: (!attr.is_empty()).then(|| format!("#[sea_orm({})]", attr.join(", "))),
        request_type: format!("Option<{}>", kind.request_type()),
        request_attr: (kind == Kind::Date)
            .then(|| "#[serde(default, deserialize_with = \"jackson::local_date\")]".to_owned()),
        response_type,
        response_value,
        query_type,
        query_parse,
        condition,
    };
    Ok(Field {
        column: Rc::new(rust),
        kind,
        name,
        nullable,
        primary,
        in_save,
        in_response: c.list_operation_result == Some(true),
    })
}

/// 新增/修改请求的校验，对应 `saveReqVO.vm`：非空且非主键的字段，字符串 `@NotEmpty`，其它 `@NotNull`。
fn check(c: &ColumnData, f: &Field) -> Option<String> {
    if c.nullable == Some(true) || f.primary {
        return None;
    }
    let json = literal(c.java_field.as_deref().unwrap_or_default());
    let message = literal(&format!(
        "{}不能为空",
        c.column_comment.as_deref().unwrap_or_default()
    ));
    let field = &f.column.field;
    Some(if f.kind == Kind::Str {
        format!("v.check({json}, not_empty(self.{field}.as_deref()), {message});")
    } else {
        format!("v.check({json}, self.{field}.is_some(), {message});")
    })
}

/// 新增时一个字段的值（`BeanUtils.toBean` 复制请求里的字段，`DefaultDBFieldHandler` 填审计字段，租户拦截器写
/// `tenant_id`；为空的字段不写，由列默认值决定）。
fn create_value(f: &Field, has_updater: bool) -> String {
    let field = &f.column.field;
    let wrap = |value: &str| {
        if f.nullable {
            format!("Some({value})")
        } else {
            value.to_owned()
        }
    };
    match f.name.as_str() {
        _ if f.primary => {
            format!("yudao_framework::db::request_id(db.get_database_backend(), req.{field})")
        }
        "tenant_id" => "Set(tenant.insert_id()?)".to_owned(),
        "create_time" | "update_time" => format!("Set({})", wrap("now")),
        "creator" => {
            let operator = if has_updater {
                "operator.clone()"
            } else {
                "operator"
            };
            if f.nullable {
                format!("Set({operator})")
            } else {
                format!("Set({operator}.unwrap_or_default())")
            }
        }
        "updater" if f.nullable => "Set(operator)".to_owned(),
        "updater" => "Set(operator.unwrap_or_default())".to_owned(),
        _ if !f.in_save => "NotSet".to_owned(),
        _ => {
            let to_entity = f.kind.to_entity();
            let value = wrap(to_entity);
            if value == "v" {
                format!("req.{field}.map_or(NotSet, Set)")
            } else if to_entity.ends_with('?') {
                format!(
                    "match req.{field} {{\n            Some(v) => Set({value}),\n            None => NotSet,\n        }}"
                )
            } else {
                format!("req.{field}.map_or(NotSet, |v| Set({value}))")
            }
        }
    }
}

fn obj(column: &Rc<RustColumn>) -> Value {
    Value::Obj(column.clone() as Rc<dyn Object>)
}

fn strs(lines: impl IntoIterator<Item = String>) -> Value {
    Value::list(lines.into_iter().map(Value::str).collect())
}

fn columns_where(fields: &[Field], keep: impl Fn(&Field) -> bool) -> Value {
    Value::list(
        fields
            .iter()
            .filter(|f| keep(f))
            .map(|f| obj(&f.column))
            .collect(),
    )
}

/// 推导 `$rust`；不在 Rust 生成范围时返回原因（引擎照旧输出 Java 后端）。
#[allow(clippy::too_many_lines)] // 表级片段与各文件的导入集中在一处推导
pub(crate) fn build(
    table: &TableData,
    columns: &[Rc<ColumnData>],
    scene: Option<&SceneValue>,
    names: &Names<'_>,
) -> Result<RustTable, String> {
    if table.template_type != Some(1) {
        return Err("只支持单表模板".into());
    }
    let scene = scene.filter(|s| s.scene == 1).ok_or("只支持管理后台场景")?;
    let module = table.module_name.clone().unwrap_or_default();
    let business = table.business_name.clone().unwrap_or_default();
    if !is_module_name(&module) || !is_module_name(&business) {
        return Err(format!(
            "模块名 {module}、业务名 {business} 要是 Rust 模块名"
        ));
    }
    let primaries: Vec<&Rc<ColumnData>> = columns
        .iter()
        .filter(|c| c.primary_key == Some(true))
        .collect();
    let [primary] = primaries.as_slice() else {
        return Err("要有且只有一个主键列".into());
    };
    if Kind::of(primary) != Some(Kind::Long)
        || SPECIAL.iter().any(|s| {
            primary
                .column_name
                .as_deref()
                .is_some_and(|n| n.eq_ignore_ascii_case(s))
        })
    {
        return Err(format!(
            "主键 {} 要是 BIGINT（Java Long）",
            describe(primary)
        ));
    }
    check_special(columns)?;
    let has = |name: &str| find(columns, name).is_some();
    let nullable = |name: &str| find(columns, name).is_some_and(|c| c.nullable == Some(true));
    let tenant = has("tenant_id");
    let soft_delete = has("deleted");
    let has_updater = has("updater");

    let mut fields = Vec::new();
    let mut checks = Vec::new();
    let mut seen = HashSet::new();
    for c in columns {
        if c.column_name
            .as_deref()
            .is_some_and(|n| n.eq_ignore_ascii_case("deleted"))
        {
            continue;
        }
        if c.html_type.as_deref() == Some("checkbox") {
            return Err("多选框（集合字段）不在 Rust 生成范围".into());
        }
        let kind =
            Kind::of(c).ok_or_else(|| format!("字段 {} 的类型不在 Rust 生成范围", describe(c)))?;
        let f = field(c, kind)?;
        if !seen.insert(f.column.field.clone()) {
            return Err(format!("字段名 {} 重复", f.column.field));
        }
        if f.in_save {
            checks.extend(check(c, &f));
        }
        fields.push(f);
    }
    let pk = fields
        .iter()
        .find(|f| f.primary)
        .map(|f| f.column.clone())
        .ok_or("没有主键字段")?;

    let create_fields: Vec<String> = fields
        .iter()
        .map(|f| format!("{}: {},", f.column.field, create_value(f, has_updater)))
        .collect();
    let update_values: Vec<String> = fields
        .iter()
        .filter(|f| f.in_save && !f.primary)
        .map(|f| {
            format!(
                "if let Some(v) = req.{} {{\n        columns.push((Column::{}, {}.into()));\n    }}",
                f.column.field,
                f.column.variant,
                f.kind.to_entity()
            )
        })
        .collect();
    // 修改时由 repo 写的审计字段（`DefaultDBFieldHandler#updateFill`）
    let updater = has_updater.then(|| {
        if nullable("updater") {
            "operator"
        } else {
            "operator.unwrap_or_default()"
        }
    });
    let update_time = has("update_time");
    let narrow = fields
        .iter()
        .any(|f| f.in_save && !f.primary && f.kind == Kind::Small);
    let create_operator = has("creator") || has_updater;
    let update_operator = has_updater;
    let create_now = has("create_time") || has("update_time");

    // dto.rs 的导入
    let save_kinds: Vec<Kind> = fields
        .iter()
        .filter(|f| f.in_save)
        .map(|f| f.kind)
        .collect();
    let response_kinds: Vec<Kind> = fields
        .iter()
        .filter(|f| f.in_response)
        .map(|f| f.kind)
        .collect();
    let query_types: Vec<&str> = fields
        .iter()
        .filter_map(|f| f.column.query_type.as_deref())
        .collect();
    let mut dto_imports = Vec::new();
    let query_date = query_types
        .iter()
        .any(|t| t.contains("NaiveDate>") || t.contains("NaiveDate;"));
    let query_date_time = query_types.iter().any(|t| t.contains("NaiveDateTime"));
    match (query_date, query_date_time) {
        (true, true) => dto_imports.push("use chrono::{NaiveDate, NaiveDateTime};"),
        (true, false) => dto_imports.push("use chrono::NaiveDate;"),
        (false, true) => dto_imports.push("use chrono::NaiveDateTime;"),
        (false, false) => {}
    }
    dto_imports.extend([
        "use serde::{Deserialize, Serialize};",
        "use utoipa::ToSchema;",
        "use validator::{Validate, ValidationErrors};",
    ]);
    if response_kinds.contains(&Kind::Long) {
        dto_imports.push("use yudao_framework::util::json::JsonLong;");
    }
    let date = save_kinds.contains(&Kind::Date) || response_kinds.contains(&Kind::Date);
    let date_time =
        save_kinds.contains(&Kind::DateTime) || response_kinds.contains(&Kind::DateTime);
    match (date, date_time) {
        (true, true) => {
            dto_imports.push("use yudao_framework::util::time::{JsonDate, JsonDateTime};")
        }
        (true, false) => dto_imports.push("use yudao_framework::util::time::JsonDate;"),
        (false, true) => dto_imports.push("use yudao_framework::util::time::JsonDateTime;"),
        (false, false) => {}
    }
    if checks.iter().any(|check| check.contains("not_empty(")) {
        dto_imports.push("use yudao_framework::validation::{Violations, not_empty};");
    } else if !checks.is_empty() {
        dto_imports.push("use yudao_framework::validation::Violations;");
    }
    if save_kinds.contains(&Kind::Date) {
        dto_imports.push("use yudao_framework::web::{PageParam, jackson};");
    } else {
        dto_imports.push("use yudao_framework::web::PageParam;");
    }

    // service.rs 的导入
    let uses_not_set = create_fields.iter().any(|f| f.contains("NotSet"));
    let uses_set = create_fields
        .iter()
        .any(|f| f.replace("NotSet", "").contains("Set"));
    let mut orm = Vec::new();
    if uses_not_set {
        orm.push("ActiveValue::NotSet");
    }
    if uses_set {
        orm.push("ActiveValue::Set");
    }
    orm.push("ConnectionTrait");
    let mut service_imports = vec![if orm.len() == 1 {
        "use sea_orm::ConnectionTrait;".to_owned()
    } else {
        format!("use sea_orm::{{{}}};", orm.join(", "))
    }];
    if tenant {
        service_imports.push("use yudao_framework::tenant::TenantCtx;".to_owned());
    }
    service_imports.push("use yudao_framework::web::PageResult;".to_owned());
    service_imports.push("use yudao_framework::{Error, Result};".to_owned());

    let snake = to_underline_case(names.simple_class_name).to_lowercase();
    let comment = one_line(table.class_comment.as_deref());
    let table_name = table.table_name.clone().unwrap_or_default();
    let props: Vec<(&'static str, Value)> = vec![
        ("module", Value::str(&module)),
        ("business", Value::str(&business)),
        ("name", Value::str(names.simple_class_name)),
        ("snake", Value::str(&snake)),
        (
            "errorConst",
            Value::str(format!("{}_NOT_EXISTS", snake.to_uppercase())),
        ),
        ("tableName", Value::str(&table_name)),
        ("tableLiteral", Value::str(literal(&table_name))),
        ("comment", Value::str(&comment)),
        (
            "notExists",
            Value::str(literal(&format!("{comment}不存在"))),
        ),
        (
            "tag",
            Value::str(literal(&format!("{} - {comment}", scene.name))),
        ),
        (
            "routeBase",
            Value::str(format!("/{module}/{}", names.strike_case)),
        ),
        ("permissionPrefix", Value::str(names.permission_prefix)),
        ("tenant", Value::Bool(tenant)),
        ("softDelete", Value::Bool(soft_delete)),
        ("deleteBatch", Value::Bool(names.delete_batch)),
        ("pk", obj(&pk)),
        ("entityColumns", columns_where(&fields, |_| true)),
        ("saveColumns", columns_where(&fields, |f| f.in_save)),
        ("responseColumns", columns_where(&fields, |f| f.in_response)),
        (
            "queryColumns",
            columns_where(&fields, |f| f.column.condition.is_some()),
        ),
        ("checks", strs(checks)),
        ("createFields", strs(create_fields)),
        ("updateValues", strs(update_values)),
        ("updater", Value::opt_str(updater)),
        ("updateTime", Value::Bool(update_time)),
        ("audited", Value::Bool(updater.is_some() || update_time)),
        (
            "responseArg",
            Value::str(if fields.iter().any(|f| f.in_response) {
                "m"
            } else {
                "_"
            }),
        ),
        (
            "summaryCreate",
            Value::str(literal(&format!("创建{comment}"))),
        ),
        (
            "summaryUpdate",
            Value::str(literal(&format!("更新{comment}"))),
        ),
        (
            "summaryDelete",
            Value::str(literal(&format!("删除{comment}"))),
        ),
        (
            "summaryDeleteList",
            Value::str(literal(&format!("批量删除{comment}"))),
        ),
        ("summaryGet", Value::str(literal(&format!("获得{comment}")))),
        (
            "summaryPage",
            Value::str(literal(&format!("获得{comment}分页"))),
        ),
        ("narrow", Value::Bool(narrow)),
        ("createOperator", Value::Bool(create_operator)),
        ("updateOperator", Value::Bool(update_operator)),
        ("createNow", Value::Bool(create_now)),
        ("caller", Value::Bool(tenant || create_operator)),
        (
            "dtoImports",
            strs(dto_imports.into_iter().map(str::to_owned)),
        ),
        ("serviceImports", strs(service_imports)),
    ];
    Ok(RustTable { props })
}

#[cfg(test)]
mod tests {
    use super::super::engine::{CodegenBackend, CodegenSettings, GenerateInput, execute};
    use super::super::model::{ColumnData, TableData};

    struct Col {
        name: &'static str,
        data_type: &'static str,
        java_type: &'static str,
        nullable: bool,
        condition: Option<&'static str>,
    }

    fn col(
        name: &'static str,
        data_type: &'static str,
        java_type: &'static str,
        nullable: bool,
    ) -> Col {
        Col {
            name,
            data_type,
            java_type,
            nullable,
            condition: None,
        }
    }

    fn query(mut c: Col, condition: &'static str) -> Col {
        c.condition = Some(condition);
        c
    }

    fn camel(name: &str) -> String {
        super::camel(name, false)
    }

    /// 按 `CodegenBuilder` 的默认值组装字段：主键只在修改里，审计、租户、逻辑删除列不进请求与响应。
    fn columns(list: Vec<Col>) -> Vec<ColumnData> {
        list.into_iter()
            .enumerate()
            .map(|(index, c)| {
                let primary = index == 0;
                let base =
                    ["creator", "updater", "update_time", "deleted", "tenant_id"].contains(&c.name);
                ColumnData {
                    id: Some(index as i64 + 1),
                    column_name: Some(c.name.to_owned()),
                    data_type: Some(c.data_type.to_owned()),
                    column_comment: Some(format!("{}说明", c.name)),
                    nullable: Some(c.nullable),
                    primary_key: Some(primary),
                    ordinal_position: Some(index as i32 + 1),
                    java_type: Some(c.java_type.to_owned()),
                    java_field: Some(camel(c.name)),
                    create_operation: Some(!primary && !base && c.name != "create_time"),
                    update_operation: Some(!base && c.name != "create_time"),
                    list_operation: Some(c.condition.is_some()),
                    list_operation_condition: Some(c.condition.unwrap_or("=").to_owned()),
                    list_operation_result: Some(!base),
                    html_type: Some("input".to_owned()),
                    ..ColumnData::default()
                }
            })
            .collect()
    }

    fn table(name: &str, business: &str, class_name: &str) -> TableData {
        TableData {
            id: Some(1),
            scene: Some(1),
            table_name: Some(name.to_owned()),
            table_comment: Some("演示订单表".to_owned()),
            module_name: Some("infra".to_owned()),
            business_name: Some(business.to_owned()),
            class_name: Some(class_name.to_owned()),
            class_comment: Some("演示订单".to_owned()),
            author: Some("芋道源码".to_owned()),
            template_type: Some(1),
            front_type: Some(20),
            parent_menu_id: Some(2),
            ..TableData::default()
        }
    }

    fn order_columns() -> Vec<Col> {
        vec![
            col("order_no", "BIGINT", "Long", false),
            query(col("title", "VARCHAR", "String", false), "LIKE"),
            query(col("status", "TINYINT", "Integer", false), "="),
            query(col("ship_date", "DATE", "LocalDate", true), "BETWEEN"),
            col("paid", "BIT", "Boolean", true),
            query(col("amount", "DOUBLE", "Double", true), ">="),
            col("type", "VARCHAR", "String", true),
            query(col("buyer_id", "BIGINT", "Long", true), "="),
            col("creator", "VARCHAR", "String", true),
            query(
                col("create_time", "TIMESTAMP", "LocalDateTime", false),
                "BETWEEN",
            ),
            col("updater", "VARCHAR", "String", true),
            col("update_time", "TIMESTAMP", "LocalDateTime", false),
            col("deleted", "BIT", "Boolean", false),
            col("tenant_id", "BIGINT", "Long", false),
        ]
    }

    fn generate(
        backend: CodegenBackend,
        table: &TableData,
        columns: &[ColumnData],
    ) -> Vec<(String, String)> {
        let settings = CodegenSettings {
            backend,
            ..CodegenSettings::default()
        };
        let input = GenerateInput {
            db_type: "MYSQL",
            table,
            columns,
            sub_tables: &[],
            sub_columns_list: &[],
        };
        execute(&settings, &input).unwrap_or_else(|error| panic!("{error:?}"))
    }

    fn file<'a>(files: &'a [(String, String)], suffix: &str) -> &'a str {
        &files
            .iter()
            .find(|(path, _)| path.ends_with(suffix))
            .unwrap_or_else(|| panic!("{suffix}"))
            .1
    }

    #[test]
    fn rust_backend_files() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let files = generate(CodegenBackend::Rust, &table, &columns(order_columns()));
        let paths: Vec<&str> = files.iter().map(|(path, _)| path.as_str()).collect();
        assert_eq!(
            paths,
            [
                "rust/infra/src/demoorder/mod.rs",
                "rust/infra/src/demoorder/handler.rs",
                "rust/infra/src/demoorder/dto.rs",
                "rust/infra/src/demoorder/service.rs",
                "rust/infra/src/demoorder/repo.rs",
                "rust/infra/src/entity/demoorder.rs",
                "rust/infra/src/error_code_手动操作.rs",
                "sql/sql.sql",
                "yudao-ui-admin-vue3/src/views/infra/demoorder/index.vue",
                "yudao-ui-admin-vue3/src/views/infra/demoorder/DemoOrderForm.vue",
                "yudao-ui-admin-vue3/src/api/infra/demoorder/index.ts",
            ]
        );
        for (path, code) in &files[..7] {
            // 没有未解析的模板引用
            assert!(!code.contains('$'), "{path}:\n{code}");
        }
        let entity = file(&files, "entity/demoorder.rs");
        for snippet in [
            "#[sea_orm(table_name = \"infra_demo_order\")]",
            "    #[sea_orm(primary_key)]\n    pub order_no: i64,",
            "pub status: i16,",
            "pub ship_date: Option<Date>,",
            "pub paid: Option<bool>,",
            "pub r#type: Option<String>,",
            "pub create_time: DateTime,",
            "pub tenant_id: i64,",
        ] {
            assert!(entity.contains(snippet), "{snippet}:\n{entity}");
        }
        assert!(!entity.contains("deleted:"), "{entity}");
        let dto = file(&files, "demoorder/dto.rs");
        for snippet in [
            "#[serde(default, deserialize_with = \"jackson::local_date\")]\n    pub ship_date: Option<JsonDate>,",
            "v.check(\"title\", not_empty(self.title.as_deref()), \"title说明不能为空\");",
            "v.check(\"status\", self.status.is_some(), \"status说明不能为空\");",
            "pub ship_date: [Option<NaiveDate>; 2],",
            "pub create_time: [Option<NaiveDateTime>; 2],",
            "pub order_no: JsonLong,",
            "ship_date: m.ship_date.map(JsonDate),",
            "status: i32::from(m.status),",
            "use chrono::{NaiveDate, NaiveDateTime};",
        ] {
            assert!(dto.contains(snippet), "{snippet}:\n{dto}");
        }
        // 审计、租户列不在请求里
        assert!(!dto.contains("pub tenant_id: Option<i64>"), "{dto}");
        let handler = file(&files, "demoorder/handler.rs");
        for snippet in [
            ".route(\"/infra/demo-order/delete-list\", delete(delete_demo_order_list))",
            "auth.has_permission(\"infra:demo-order:create\").await?;",
            "path = \"/admin-api/infra/demo-order/page\", tag = \"管理后台 - 演示订单\"",
            "ship_date: params.prop_date_range(\"shipDate\")?,",
            "title: params.prop_string(\"title\"),",
            "amount: params.prop_f64(\"amount\")?,",
            "let id = params.required_long(\"id\")?;\n    auth.has_permission(\"infra:demo-order:delete\").await?;",
        ] {
            assert!(handler.contains(snippet), "{snippet}:\n{handler}");
        }
        let service = file(&files, "demoorder/service.rs");
        for snippet in [
            "order_no: yudao_framework::db::request_id(db.get_database_backend(), req.order_no),",
            "tenant_id: Set(tenant.insert_id()?),",
            "creator: Set(operator.clone()),",
            "update_time: Set(now),",
            "Some(v) => Set(narrow(v)?),",
            "ship_date: req.ship_date.map_or(NotSet, |v| Set(Some(v.0))),",
            "let id = validate_demo_order_exists(db, tenant, req.order_no).await?;",
            "columns.push((Column::ShipDate, v.0.into()));",
            "fn narrow(value: i32) -> Result<i16>",
        ] {
            assert!(service.contains(snippet), "{snippet}:\n{service}");
        }
        let repo = file(&files, "demoorder/repo.rs");
        for snippet in [
            ".filter(tenant.condition(Column::TenantId))\n        .filter(not_deleted(Entity))",
            "mark_deleted(Entity::update_many())",
            "Column::ShipDate.between(begin, end)",
            "select.filter(Column::Title.contains(v))",
            "select.filter(Column::Amount.gte(v))",
            "order_by_desc(Column::OrderNo)",
            "update = update.col_expr(Column::Updater, Expr::value(operator));",
        ] {
            assert!(repo.contains(snippet), "{snippet}:\n{repo}");
        }
        assert!(
            file(&files, "error_code_手动操作.rs").contains(
                "pub(crate) const DEMO_ORDER_NOT_EXISTS: ErrorCode = ErrorCode::new(1_000_000_000, \"演示订单不存在\");"
            )
        );
        assert!(file(&files, "sql/sql.sql").contains("'infra:demo-order:query'"));
    }

    /// 没有租户、逻辑删除与审计列：不按租户过滤、物理删除，handler 不取 `Caller`。
    #[test]
    fn plain_table() {
        let table = table("infra_demo_plain", "demoplain", "DemoPlain");
        let list = vec![
            col("id", "BIGINT", "Long", false),
            query(col("name", "VARCHAR", "String", true), "="),
            col("visit_date", "DATE", "LocalDate", false),
        ];
        let files = generate(CodegenBackend::Rust, &table, &columns(list));
        let repo = file(&files, "demoplain/repo.rs");
        assert!(repo.contains("Entity::delete_many()"), "{repo}");
        assert!(
            repo.contains("fn scoped() -> Select<Entity> {\n    Entity::find()\n}"),
            "{repo}"
        );
        assert!(repo.contains("if columns.is_empty() {"), "{repo}");
        assert!(
            !repo.contains("TenantCtx") && !repo.contains("not_deleted"),
            "{repo}"
        );
        assert!(repo.contains("select.filter(Column::Name.eq(v))"), "{repo}");
        let handler = file(&files, "demoplain/handler.rs");
        assert!(!handler.contains("Caller"), "{handler}");
        let service = file(&files, "demoplain/service.rs");
        assert!(
            service.contains("visit_date: req.visit_date.map_or(NotSet, |v| Set(v.0)),"),
            "{service}"
        );
        assert!(!service.contains("let now"), "{service}");
        assert!(!service.contains("fn narrow"), "{service}");
        for (path, code) in &files[..7] {
            assert!(!code.contains('$'), "{path}:\n{code}");
        }
    }

    fn java_backend(files: &[(String, String)]) -> bool {
        files
            .iter()
            .any(|(path, _)| path.ends_with("DemoOrderServiceImpl.java"))
            && !files.iter().any(|(path, _)| path.starts_with("rust/"))
    }

    #[test]
    fn out_of_scope_tables_keep_java_backend() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        // Java 配置
        assert!(java_backend(&generate(
            CodegenBackend::Java,
            &table,
            &columns(order_columns())
        )));
        // 不支持的字段类型
        let mut list = order_columns();
        list.push(col("price", "DECIMAL", "BigDecimal", true));
        assert!(java_backend(&generate(
            CodegenBackend::Rust,
            &table,
            &columns(list)
        )));
        // 非日期字段的 BETWEEN
        let mut list = order_columns();
        list[2] = query(col("status", "TINYINT", "Integer", false), "BETWEEN");
        assert!(java_backend(&generate(
            CodegenBackend::Rust,
            &table,
            &columns(list)
        )));
        // 主键不是 BIGINT
        let mut list = order_columns();
        list[0] = col("order_no", "VARCHAR", "String", false);
        assert!(java_backend(&generate(
            CodegenBackend::Rust,
            &table,
            &columns(list)
        )));
        // 用户 APP 场景
        let mut app = table.clone();
        app.scene = Some(2);
        let files = generate(CodegenBackend::Rust, &app, &columns(order_columns()));
        assert!(
            files
                .iter()
                .any(|(path, _)| path.ends_with("AppDemoOrderController.java"))
        );
    }

    /// 同一张表 Java 配置下的输出与 Rust 配置下的前端、菜单 SQL 一致。
    #[test]
    fn front_and_sql_unchanged() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let columns = columns(order_columns());
        let rust = generate(CodegenBackend::Rust, &table, &columns);
        let java = generate(CodegenBackend::Java, &table, &columns);
        let tail = |files: &[(String, String)]| {
            files
                .iter()
                .filter(|(path, _)| {
                    !path.starts_with("rust/") && !path.starts_with("yudao-module-")
                })
                .cloned()
                .collect::<Vec<_>>()
        };
        assert_eq!(tail(&rust), tail(&java));
    }
}
