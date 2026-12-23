//! Rust 原生后端（`codegen/rust/*.vm`）的模板数据：模板里的 `$rust`。
//!
//! 按 rust/AGENTS.md 第 3～6 节生成 `rust/<模块>/src/<业务>/` 下的 `mod.rs`、`handler.rs`、`dto.rs`、
//! `service.rs`、`repo.rs`，`rust/<模块>/src/entity/<业务>.rs`，以及待手工并入 `enums/error_code.rs` 的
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
//! - 管理后台场景、单表模板（`templateType = 1`）；模块名、业务名是 Rust 模块名；类名（去掉模块前缀后）以大写
//!   英文字母开头、只含英文字母与数字（拼成结构体名）；
//! - 只有一个主键列，且为 `BIGINT`（Java `Long`）；
//! - 字段名（生成配置的 `javaField`）转下划线后是小写字母开头的蛇形（`_1`、`$price` 等不在范围），各列不完全相同。
//!   Rust 字段名并掉连续与末尾的下划线（`foo__bar` → `foo_bar`）；不同字段落到同一个字段名或列枚举名时按列顺序
//!   后到的加序号（`foo_bar_2`；枚举名与字段名推出的不同时写 `enum_name`），JSON 名（serde `rename`）与列名
//!   （`column_name`）保持原样；
//! - 字段类型：`String`；`Integer`（`INTEGER`、`TINYINT`、`SMALLINT`）；`Short`（`TINYINT`、`SMALLINT`）；
//!   `Long`（`BIGINT`）；`Boolean`（`BIT`、`BOOLEAN`）；`Double`（`DOUBLE`、`FLOAT`）；`LocalDateTime`（`TIMESTAMP`）；
//!   `LocalDate`（`DATE`）。`BigDecimal`、`LocalTime`、`byte[]`、`REAL`、集合字段（多选框）等不在范围；
//! - PostgreSQL 数据源按表的实际列类型再确认（[`SourceTypes`]，导入的元数据只存 JDBC 类型）：只收基础类型
//!   `varchar`/`text`/`bpchar`、`int2`、`int4`、`int8`、`bool`、`float8`、`timestamp`、`date`，`deleted` 为 `bool`
//!   或 `int2`。自定义枚举（元数据为 `VARCHAR`）、`timestamptz`（`TIMESTAMP`）、`bit(n)`（`BIT`）、域、`money`
//!   等按 Rust 类型读写会失败（sqlx 解码或运算符报错，PostgreSQL 17 实测），输出 Java 后端；MySQL 不做这项确认；
//! - 查询条件：`BETWEEN` 只用于日期、日期时间字段，`LIKE` 只用于字符串字段；
//! - 设了字典类型的响应字段，导出时按字典转 label（字段为字符串、整数或布尔）；
//! - 没有开启导入（`importEnable`）：开启时 Vue 页与菜单 SQL 带导入按钮，Rust 不生成导入接口，由引擎直接
//!   输出 Java 后端。
//!
//! 导出 Excel（`/export-excel`）照 `controller.vm`：同分页的条件与校验、`export` 权限码、不分页查全部、RespVO
//! 字段按列顺序、表头取列注释。

use std::any::Any;
use std::collections::HashSet;
use std::rc::Rc;

use super::velocity::{Object, Value};
use crate::codegen::meta::model::{ColumnData, SceneValue, TableData};
use crate::codegen::meta::naming::to_underline_case;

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

/// 生成配置的 Java 字段名按 Java 模板的规则转成下划线形式（`fooBar` → `foo_bar`，未规范化）。
fn field_var(c: &ColumnData) -> String {
    to_underline_case(c.java_field.as_deref().unwrap_or_default()).to_lowercase()
}

/// Rust 字段名：连续的下划线并成一个、去掉末尾的下划线（`foo__bar` → `foo_bar`），符合 rustc 的蛇形命名。
fn snake_ident(var: &str) -> String {
    var.split('_')
        .filter(|word| !word.is_empty())
        .collect::<Vec<_>>()
        .join("_")
}

/// `base` 没被占用时直接用，否则依次加 `{sep}2`、`{sep}3`……，跳过 `reserved`（各列不加序号时的名字）与已用的名字。
fn unique_name(
    base: String,
    sep: &str,
    reserved: &HashSet<String>,
    taken: &mut HashSet<String>,
) -> String {
    let name = if taken.contains(&base) {
        let mut n = 2;
        loop {
            let candidate = format!("{base}{sep}{n}");
            if !reserved.contains(&candidate) && !taken.contains(&candidate) {
                break candidate;
            }
            n += 1;
        }
    } else {
        base
    };
    taken.insert(name.clone());
    name
}

/// 由小写字母开头的单词与单个下划线组成（`order_no`、`foo_bar`）。这样的字段名 SeaORM 能由列枚举名还原出列名；
/// 数字开头的单词（`foo_1`）会在 `to_snake_case` 里被改写，要显式写列名。
fn is_plain_snake(var: &str) -> bool {
    var.split('_').all(|word| {
        word.bytes().next().is_some_and(|b| b.is_ascii_lowercase())
            && word
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
    })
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
    /// 接口文档里的必填标记，与 [`check`] 的非空校验一致。
    required: bool,
    response_type: String,
    response_value: String,
    query_type: Option<String>,
    query_parse: Option<String>,
    /// 接口文档里的查询参数。
    query_param: Option<String>,
    condition: Option<String>,
    /// 导出 Excel 的表头（`@ExcelProperty` 取列注释）与单元格表达式（`m` 为 entity，字典列经 `dict` 转 label）。
    excel_header: String,
    excel_value: String,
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
            "required" => Value::Bool(self.required),
            "responseType" => Value::str(&self.response_type),
            "responseValue" => Value::str(&self.response_value),
            "queryType" => opt(&self.query_type),
            "queryParse" => opt(&self.query_parse),
            "queryParam" => opt(&self.query_param),
            "condition" => opt(&self.condition),
            "excelHeader" => Value::str(&self.excel_header),
            "excelValue" => Value::str(&self.excel_value),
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

/// 数据源里表的实际列类型（预览、下载时读取）。导入时存的是 JDBC 类型：PostgreSQL 的枚举归为 `VARCHAR`、
/// `timestamptz` 归为 `TIMESTAMP`、`bit(n)` 与 `bool` 都是 `BIT`，按存下的类型生成的 `String`、`NaiveDateTime`、
/// `bool` 读这些列时 sqlx 报类型不符，写入与比较也失败，所以要按实际类型确认。
pub(crate) enum SourceTypes {
    /// 不核对：Java 后端、非单表、MySQL 数据源（MySQL 按导入的类型生成，未逐列核对实际类型）。
    Unchecked,
    /// PostgreSQL 各列：（小写列名，`typname`，`typtype`）。
    Postgres(Vec<(String, String, String)>),
    /// 读取失败的原因。
    Unavailable(String),
}

/// PostgreSQL 列的实际类型要在其中（只收基础类型 `typtype = 'b'`；域、枚举、复合都不收）。
fn postgres_types(c: &ColumnData, kind: Option<Kind>) -> &'static [&'static str] {
    let deleted = c
        .column_name
        .as_deref()
        .is_some_and(|n| n.eq_ignore_ascii_case("deleted"));
    if deleted {
        return match c.data_type.as_deref() {
            Some("BIT" | "BOOLEAN") => &["bool"],
            _ => &["int2"],
        };
    }
    match kind {
        Some(Kind::Str) => &["varchar", "text", "bpchar"],
        Some(Kind::Small) => &["int2"],
        Some(Kind::Int) => &["int4"],
        Some(Kind::Long) => &["int8"],
        Some(Kind::Bool) => &["bool"],
        Some(Kind::Double) => &["float8"],
        Some(Kind::DateTime) => &["timestamp"],
        Some(Kind::Date) => &["date"],
        None => &[],
    }
}

/// 按数据源的实际列类型确认生成的 Rust 类型能读写。
fn check_source(columns: &[Rc<ColumnData>], source: &SourceTypes) -> Result<(), String> {
    let actual = match source {
        SourceTypes::Unchecked => return Ok(()),
        SourceTypes::Unavailable(reason) => {
            return Err(format!(
                "读不到数据源里表的实际列类型，无法确认能否按 Rust 类型读写：{reason}"
            ));
        }
        SourceTypes::Postgres(actual) => actual,
    };
    for c in columns {
        let name = c.column_name.as_deref().unwrap_or_default().to_lowercase();
        let Some((_, type_name, typtype)) = actual.iter().find(|(n, _, _)| *n == name) else {
            return Err(format!(
                "列 {name} 不在数据源的表里（生成配置与表结构不同步，可先同步）"
            ));
        };
        let allowed = postgres_types(c, Kind::of(c));
        if typtype != "b" || !allowed.contains(&type_name.as_str()) {
            let shown = match typtype.as_str() {
                "e" => format!("枚举 {type_name}"),
                "d" => format!("域 {type_name}"),
                "c" => format!("复合类型 {type_name}"),
                _ => type_name.clone(),
            };
            return Err(format!(
                "列 {} 在 PostgreSQL 的实际类型是 {shown}，Rust 生成按 {} 读写只支持 {}",
                describe(c),
                c.data_type.as_deref().unwrap_or_default(),
                allowed.join("、")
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
fn field(c: &ColumnData, kind: Kind, var: &str, variant: String) -> Result<Field, String> {
    let column = c.column_name.clone().unwrap_or_default();
    let name = column.to_lowercase();
    let primary = c.primary_key == Some(true);
    let special = SPECIAL.contains(&name.as_str());
    let json = c.java_field.clone().unwrap_or_default();
    // Java 字段名转下划线后要是小写字母开头的蛇形（`_1`、`$price`、非 ASCII 不在范围）
    let field = is_snake(&field_var(c))
        .then(|| field_ident(var))
        .flatten()
        .ok_or_else(|| format!("字段 {json} 不能作为 Rust 标识符"))?;
    if var == "page" {
        return Err("字段名 page 与分页参数冲突".into());
    }
    // 列枚举名与字段名推出的不同（与别的字段撞名后加了序号）时用 `enum_name` 指定；这时列名必须显式写出，
    // 否则 SeaORM 会按改后的枚举名推列名
    let explicit_variant = variant != camel(var, true);
    // 主键与 `tenant_id` 总是非空
    let nullable = c.nullable == Some(true) && !primary && name != "tenant_id";
    let mut attr = Vec::new();
    if primary {
        attr.push("primary_key".to_owned());
    }
    if column != var || explicit_variant || !is_plain_snake(var) {
        attr.push(format!("column_name = {}", literal(&column)));
    }
    if explicit_variant {
        attr.push(format!("enum_name = {}", literal(&variant)));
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
    // 日期与日期时间在查询串里是文本，区间传两个值
    let query_param = query_type.as_deref().map(|ty| {
        let ty = if ty.starts_with('[') {
            "Option<Vec<String>>"
        } else if ty.contains("Naive") {
            "Option<String>"
        } else {
            ty
        };
        format!("({} = {ty}, Query)", literal(&json))
    });
    // 导出：RespVO 的 `@ExcelProperty`；设了字典类型的走 `DictConvert`（按 `String.valueOf` 找 label）
    let dict_type = c.dict_type.as_deref().filter(|d| !d.is_empty());
    let excel_value = match dict_type {
        Some(dict) if c.list_operation_result == Some(true) => {
            if !matches!(
                kind,
                Kind::Str | Kind::Small | Kind::Int | Kind::Long | Kind::Bool
            ) {
                return Err(format!(
                    "字段 {} 的字典导出只支持字符串、整数与布尔",
                    describe(c)
                ));
            }
            if nullable {
                format!("dict.cell({}, m.{field})", literal(dict))
            } else {
                format!("dict.cell({}, Some(m.{field}))", literal(dict))
            }
        }
        _ => format!("m.{field}"),
    };
    let rust = RustColumn {
        rename: (camel(var, false) != json).then(|| literal(&json)),
        field,
        variant,
        comment: one_line(c.column_comment.as_deref()),
        entity_type,
        attr: (!attr.is_empty()).then(|| format!("#[sea_orm({})]", attr.join(", "))),
        request_type: format!("Option<{}>", kind.request_type()),
        request_attr: match kind {
            Kind::Date => {
                Some("#[serde(default, deserialize_with = \"jackson::local_date\")]".to_owned())
            }
            Kind::DateTime => Some(
                "#[serde(default, deserialize_with = \"jackson::local_date_time\")]".to_owned(),
            ),
            _ => None,
        },
        required: c.nullable != Some(true) && !primary,
        response_type,
        response_value,
        query_type,
        query_parse,
        query_param,
        condition,
        excel_header: literal(c.column_comment.as_deref().unwrap_or_default()),
        excel_value,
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
/// `tenant_id`；为空的字段不写，由列默认值决定）。`clone_operator`：creator、updater 都有时按列顺序先出现的那个
/// 取 `operator.clone()`，后出现的移走 `operator`。
fn create_value(f: &Field, clone_operator: bool) -> String {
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
        "creator" | "updater" => {
            let operator = if clone_operator {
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
    source: &SourceTypes,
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
    // 类名（去掉模块前缀后）拼成 DTO 结构体名、函数名与错误码常量：要以 ASCII 大写字母开头、只含字母数字
    let class = names.simple_class_name;
    if !class.starts_with(|c: char| c.is_ascii_uppercase())
        || !class.chars().all(|c| c.is_ascii_alphanumeric())
    {
        return Err(format!(
            "类名 {class} 要以大写英文字母开头、只含英文字母与数字"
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
    // 布尔型（BIT、BOOLEAN）的 `deleted` 按布尔比较与写入：PostgreSQL `boolean` 不能与整数比较
    let bool_deleted = find(columns, "deleted")
        .is_some_and(|c| matches!(c.data_type.as_deref(), Some("BIT" | "BOOLEAN")));
    let (not_deleted, mark_deleted) = if bool_deleted {
        ("not_deleted_bool", "mark_deleted_bool")
    } else {
        ("not_deleted", "mark_deleted")
    };
    let has_updater = has("updater");

    let mut fields = Vec::new();
    let mut checks = Vec::new();
    let is_deleted = |c: &ColumnData| {
        c.column_name
            .as_deref()
            .is_some_and(|n| n.eq_ignore_ascii_case("deleted"))
    };
    // 不同的 Java 字段名可能落到同一个 Rust 字段名（`fooBar` 与 `foo_bar`、`foo__bar` 都是 `foo_bar`）或同一个
    // 列枚举名（`foo_bar2` 与 `foo_bar_2` 都是 `FooBar2`）。按列顺序先到的保留，后到的加序号（字段名 `_2`、
    // 枚举名 `2`），序号避开各列不加序号时的名字；JSON 名（serde `rename`）与列名（`column_name`）不变。
    // Java 字段名完全相同的两列 JSON 有歧义，不生成
    let base_names: HashSet<String> = columns
        .iter()
        .filter(|c| !is_deleted(c))
        .map(|c| snake_ident(&field_var(c)))
        .collect();
    let base_variants: HashSet<String> = base_names.iter().map(|n| camel(n, true)).collect();
    let mut jsons = HashSet::new();
    let mut field_names = HashSet::new();
    let mut variants = HashSet::new();
    for c in columns {
        if is_deleted(c) {
            continue;
        }
        if c.html_type.as_deref() == Some("checkbox") {
            return Err("多选框（集合字段）不在 Rust 生成范围".into());
        }
        let kind =
            Kind::of(c).ok_or_else(|| format!("字段 {} 的类型不在 Rust 生成范围", describe(c)))?;
        let json = c.java_field.clone().unwrap_or_default();
        if !jsons.insert(json.clone()) {
            return Err(format!("Java 字段名 {json} 重复"));
        }
        let base_name = snake_ident(&field_var(c));
        let variant = unique_name(camel(&base_name, true), "", &base_variants, &mut variants);
        let name = unique_name(base_name, "_", &base_names, &mut field_names);
        let f = field(c, kind, &name, variant)?;
        if f.in_save {
            checks.extend(check(c, &f));
        }
        fields.push(f);
    }
    check_source(columns, source)?;
    let pk = fields
        .iter()
        .find(|f| f.primary)
        .map(|f| f.column.clone())
        .ok_or("没有主键字段")?;
    // 租户与审计列在 repo 里按列名找到的字段引用：字段名随 javaField（可在生成配置里改），列名不变
    let variant_of = |name: &str| {
        fields
            .iter()
            .find(|f| f.name == name)
            .map(|f| Value::str(&f.column.variant))
            .unwrap_or(Value::Null)
    };

    // creator、updater 都有时两处都用 operator：先出现的列取 clone，字段保持物理列顺序
    let first_operator = (has("creator") && has_updater)
        .then(|| {
            fields
                .iter()
                .find(|f| matches!(f.name.as_str(), "creator" | "updater"))
        })
        .flatten()
        .map(|f| f.name.clone());
    let create_fields: Vec<String> = fields
        .iter()
        .map(|f| {
            let clone_operator = first_operator.as_deref() == Some(f.name.as_str());
            format!("{}: {},", f.column.field, create_value(f, clone_operator))
        })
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
        dto_imports.push("use yudao_framework::common::util::json::JsonLong;");
    }
    let date = save_kinds.contains(&Kind::Date) || response_kinds.contains(&Kind::Date);
    let date_time =
        save_kinds.contains(&Kind::DateTime) || response_kinds.contains(&Kind::DateTime);
    match (date, date_time) {
        (true, true) => {
            dto_imports.push("use yudao_framework::common::util::time::{JsonDate, JsonDateTime};")
        }
        (true, false) => dto_imports.push("use yudao_framework::common::util::time::JsonDate;"),
        (false, true) => dto_imports.push("use yudao_framework::common::util::time::JsonDateTime;"),
        (false, false) => {}
    }
    if checks.iter().any(|check| check.contains("not_empty(")) {
        dto_imports.push("use yudao_framework::common::validation::{Violations, not_empty};");
    } else if !checks.is_empty() {
        dto_imports.push("use yudao_framework::common::validation::Violations;");
    }
    dto_imports.push("use yudao_framework::common::pojo::PageParam;");
    if save_kinds.contains(&Kind::Date) || save_kinds.contains(&Kind::DateTime) {
        dto_imports.push("use yudao_framework::web::jackson;");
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
    service_imports.push("use yudao_framework::common::pojo::PageResult;".to_owned());
    service_imports.push("use yudao_framework::{Error, Result};".to_owned());

    let snake = to_underline_case(names.simple_class_name).to_lowercase();
    let comment = one_line(table.class_comment.as_deref());
    // 导出用到的字典类型（响应字段里设了 dictType 的，按出现顺序去重）。逻辑删除列不生成字段、不导出，
    // 它的字典不算（否则生成的导出 handler 声明了用不到的字典变量，严格 lint 失败，R1-NEON-01）
    let mut dict_types: Vec<String> = Vec::new();
    for c in columns {
        if c.list_operation_result == Some(true)
            && !is_deleted(c)
            && let Some(dict) = c.dict_type.as_deref().filter(|d| !d.is_empty())
            && !dict_types.iter().any(|d| d == dict)
        {
            dict_types.push(dict.to_owned());
        }
    }
    let export_file = format!("{}.xls", table.class_comment.as_deref().unwrap_or_default());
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
        ("tenantColumn", variant_of("tenant_id")),
        ("updaterColumn", variant_of("updater")),
        ("updateTimeColumn", variant_of("update_time")),
        ("softDelete", Value::Bool(soft_delete)),
        ("notDeleted", Value::str(not_deleted)),
        ("markDeleted", Value::str(mark_deleted)),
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
            "summaryExport",
            Value::str(literal(&format!("导出{comment} Excel"))),
        ),
        ("exportFile", Value::str(literal(&export_file))),
        ("exportDict", Value::Bool(!dict_types.is_empty())),
        (
            "dictTypes",
            Value::str(
                dict_types
                    .iter()
                    .map(|d| literal(d))
                    .collect::<Vec<_>>()
                    .join(", "),
            ),
        ),
        (
            "summaryPage",
            Value::str(literal(&format!("获得{comment}分页"))),
        ),
        ("narrow", Value::Bool(narrow)),
        ("createOperator", Value::Bool(create_operator)),
        ("updateOperator", Value::Bool(update_operator)),
        // 按主键逻辑删除时的审计填充（MyBatis-Plus `deleteById`/`deleteByIds` 走 `updateFill`）；物理删除不填
        ("deleteOperator", Value::Bool(soft_delete && has_updater)),
        (
            "deleteAudited",
            Value::Bool(soft_delete && (has_updater || update_time)),
        ),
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
    use super::super::generator::{CodegenBackend, CodegenSettings, GenerateInput, execute};
    use super::SourceTypes;
    use crate::codegen::meta::model::{ColumnData, TableData};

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
        generate_with(backend, table, columns, &SourceTypes::Unchecked)
    }

    fn generate_with(
        backend: CodegenBackend,
        table: &TableData,
        columns: &[ColumnData],
        source_types: &SourceTypes,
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
            source_types,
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
            "    #[schema(required = true)]\n    pub title: Option<String>,",
            "    /// paid说明\n    pub paid: Option<bool>,",
        ] {
            assert!(dto.contains(snippet), "{snippet}:\n{dto}");
        }
        // 审计、租户列不在请求里
        assert!(!dto.contains("pub tenant_id: Option<i64>"), "{dto}");
        let handler = file(&files, "demoorder/handler.rs");
        for snippet in [
            ".route(\"/infra/demo-order/delete-list\", delete(delete_demo_order_list))",
            "auth.has_permission(\"infra:demo-order:create\").await?;",
            "path = \"/admin-api/infra/demo-order/page\",\n    tag = \"管理后台 - 演示订单\",",
            // 接口文档：查询参数与响应模型
            "        (\"pageSize\" = Option<i32>, Query),\n        (\"title\" = Option<String>, Query),\n        (\"status\" = Option<i32>, Query),\n        (\"shipDate\" = Option<Vec<String>>, Query),\n        (\"amount\" = Option<f64>, Query),",
            "responses((status = 200, body = CommonResult<PageResult<DemoOrderRespVo>>))",
            "responses((status = 200, body = CommonResult<DemoOrderRespVo>)))]",
            "request_body = DemoOrderSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]",
            "ship_date: params.prop_date_range(\"shipDate\")?,",
            "title: params.prop_string(\"title\"),",
            "amount: params.prop_f64(\"amount\")?,",
            "let id = params.required_long(\"id\")?;\n    auth.has_permission(\"infra:demo-order:delete\").await?;",
            // 导出 Excel：同分页的条件（先校验）、导出权限码、不分页、RespVO 字段按列顺序、访问日志操作类型
            "with_operate_type(get(export_demo_order_excel), operate_type::EXPORT)",
            "\"/infra/demo-order/export-excel\"",
            "let mut query = demo_order_page_query(&params)?;\n    auth.has_permission(\"infra:demo-order:export\").await?;\n    query.page = query.page.without_paging();",
            "ExcelFile::write(\"演示订单.xls\", sheet).await",
            "summary = \"导出演示订单 Excel\"",
            "            \"order_no说明\",\n            \"title说明\",",
            "            m.order_no,\n            m.title,\n            m.status,\n            m.ship_date,\n            m.paid,\n            m.amount,",
        ] {
            assert!(handler.contains(snippet), "{snippet}:\n{handler}");
        }
        // 审计、租户列不在 RespVO 里，也不导出
        assert!(
            !handler.contains("m.tenant_id") && !handler.contains("Dicts"),
            "{handler}"
        );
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
            ".filter(tenant.condition(Column::TenantId))\n        .filter(not_deleted_bool(Entity))",
            "mark_deleted_bool(Entity::update_many())",
            "use yudao_framework::db::{mark_deleted_bool, not_deleted_bool};",
            "Column::ShipDate.between(begin, end)",
            "select.filter(Column::Title.contains(v))",
            "select.filter(Column::Amount.gte(v))",
            "order_by_desc(Column::OrderNo)",
            "update = update.col_expr(Column::Updater, Expr::value(operator));",
            // 按主键逻辑删除：deleteById/deleteByIds 的更新填充（updater、update_time）
            "    operator: Option<String>,\n) -> Result<()> {\n    if ids.is_empty() {",
            "let mut update = mark_deleted_bool(Entity::update_many());\n    update = update.col_expr(Column::Updater, Expr::value(operator));\n    update = update.col_expr(\n        Column::UpdateTime,\n        Expr::value(yudao_framework::common::util::time::now()),\n    );\n    update\n        .filter(Column::OrderNo.is_in(ids.iter().copied()))",
        ] {
            assert!(repo.contains(snippet), "{snippet}:\n{repo}");
        }
        for snippet in [
            "    operator: Option<String>,\n    id: i64,\n) -> Result<()> {",
            "repo::delete_by_ids(db, tenant, &[id], operator).await",
            "    operator: Option<String>,\n    ids: &[i64],\n) -> Result<()> {",
            "repo::delete_by_ids(db, tenant, ids, operator).await",
        ] {
            assert!(service.contains(snippet), "{snippet}:\n{service}");
        }
        for snippet in [
            "service::delete_demo_order(&db, &caller.tenant, auth.operator(), id)",
            "service::delete_demo_order_list(&db, &caller.tenant, auth.operator(), &ids)",
        ] {
            assert!(handler.contains(snippet), "{snippet}:\n{handler}");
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

    /// 生成配置里改了租户与审计列的 javaField：entity 字段、列枚举随新名，repo 引用同一个列枚举（列名不变）。
    #[test]
    fn renamed_special_fields_share_column_variant() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let mut list = columns(order_columns());
        for (column, field) in [
            ("updater", "changedBy"),
            ("update_time", "changedAt"),
            ("tenant_id", "workspaceId"),
        ] {
            let c = list
                .iter_mut()
                .find(|c| c.column_name.as_deref() == Some(column))
                .unwrap();
            c.java_field = Some(field.to_owned());
        }
        let files = generate(CodegenBackend::Rust, &table, &list);
        let entity = file(&files, "entity/demoorder.rs");
        for snippet in [
            "    #[sea_orm(column_name = \"updater\")]\n    pub changed_by: Option<String>,",
            "    #[sea_orm(column_name = \"update_time\")]\n    pub changed_at: DateTime,",
            "    #[sea_orm(column_name = \"tenant_id\")]\n    pub workspace_id: i64,",
        ] {
            assert!(entity.contains(snippet), "{snippet}:\n{entity}");
        }
        let repo = file(&files, "demoorder/repo.rs");
        for snippet in [
            ".filter(tenant.condition(Column::WorkspaceId))",
            "update = update.col_expr(Column::ChangedBy, Expr::value(operator));",
            "        Column::ChangedAt,\n        Expr::value(yudao_framework::common::util::time::now()),",
        ] {
            assert!(repo.contains(snippet), "{snippet}:\n{repo}");
        }
        for stale in ["Column::TenantId", "Column::Updater", "Column::UpdateTime"] {
            assert!(!repo.contains(stale), "{stale}:\n{repo}");
        }
        let service = file(&files, "demoorder/service.rs");
        for snippet in [
            "workspace_id: Set(tenant.insert_id()?),",
            "changed_by: Set(operator),",
            "changed_at: Set(now),",
        ] {
            assert!(service.contains(snippet), "{snippet}:\n{service}");
        }
    }

    /// 管理端把字段改名后撞名：`foo_bar` 与 `foo__bar` 的列枚举名都推成 `FooBar`（287f0e5 生成后 E0428）。
    /// 后到的字段名规范成 `foo_bar_2`、列枚举名加序号且避开 `fooBar2` 推出的 `FooBar2`，各处引用同一个枚举名；
    /// JSON 名与列名不变。`_1`、`$price` 不能作为 Rust 标识符，Java 字段名完全相同的两列 JSON 有歧义，都回退 Java。
    #[test]
    fn colliding_field_names_stay_unique() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let mut list = order_columns();
        list.push(col("remark__text", "VARCHAR", "String", true));
        let mut list = columns(list);
        let rename = |list: &mut Vec<ColumnData>, column: &str, field: &str| {
            list.iter_mut()
                .find(|c| c.column_name.as_deref() == Some(column))
                .unwrap()
                .java_field = Some(field.to_owned());
        };
        for (column, field) in [
            ("title", "foo_bar"),
            ("status", "foo__bar"),
            ("amount", "fooBar2"),
            ("buyer_id", "ordinaryPrice"),
            ("remark__text", "remark__text"),
        ] {
            rename(&mut list, column, field);
        }
        let files = generate(CodegenBackend::Rust, &table, &list);
        let entity = file(&files, "entity/demoorder.rs");
        for snippet in [
            "    #[sea_orm(column_name = \"title\")]\n    pub foo_bar: String,",
            "    #[sea_orm(column_name = \"status\", enum_name = \"FooBar3\")]\n    pub foo_bar_2: i16,",
            "    #[sea_orm(column_name = \"amount\")]\n    pub foo_bar2: Option<f64>,",
            "    #[sea_orm(column_name = \"buyer_id\")]\n    pub ordinary_price: Option<i64>,",
            "    #[sea_orm(column_name = \"remark__text\")]\n    pub remark_text: Option<String>,",
        ] {
            assert!(entity.contains(snippet), "{snippet}:\n{entity}");
        }
        assert!(!entity.contains("__bar:"), "{entity}");
        let dto = file(&files, "demoorder/dto.rs");
        for snippet in [
            "    #[serde(rename = \"foo_bar\")]\n    pub foo_bar: Option<String>,",
            "    #[serde(rename = \"foo__bar\")]\n    pub foo_bar_2: Option<i32>,",
            "    pub foo_bar2: Option<f64>,",
            "    #[serde(rename = \"remark__text\")]\n    pub remark_text: Option<String>,",
        ] {
            assert!(dto.contains(snippet), "{snippet}:\n{dto}");
        }
        let repo = file(&files, "demoorder/repo.rs");
        for snippet in [
            "Column::FooBar.contains(",
            "Column::FooBar3.eq(",
            "Column::FooBar2.gte(",
            "Column::OrdinaryPrice.eq(",
        ] {
            assert!(repo.contains(snippet), "{snippet}:\n{repo}");
        }
        for stale in [
            "Column::Title",
            "Column::Status",
            "Column::Amount",
            "Column::BuyerId",
        ] {
            assert!(!repo.contains(stale), "{stale}:\n{repo}");
        }
        let service = file(&files, "demoorder/service.rs");
        assert!(
            service.contains("columns.push((Column::FooBar3, "),
            "{service}"
        );
        let handler = file(&files, "demoorder/handler.rs");
        assert!(
            handler.contains("foo_bar_2: params.prop_i32(\"foo__bar\")?,"),
            "{handler}"
        );

        for field in ["_1", "$price"] {
            let mut list = columns(order_columns());
            rename(&mut list, "title", field);
            assert!(
                java_backend(&generate(CodegenBackend::Rust, &table, &list)),
                "{field}"
            );
        }
        let mut list = columns(order_columns());
        rename(&mut list, "title", "sharedPrice");
        rename(&mut list, "type", "sharedPrice");
        assert!(java_backend(&generate(CodegenBackend::Rust, &table, &list)));
    }

    /// 物理列 updater 在 creator 之前：新增仍按列顺序写字段，先出现的 updater 取 clone，后面的 creator 移走
    /// operator（只有一个时直接移走）。
    #[test]
    fn operator_clone_follows_column_order() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let mut list = order_columns();
        let creator = list.iter().position(|c| c.name == "creator").unwrap();
        let updater = list.iter().position(|c| c.name == "updater").unwrap();
        list.swap(creator, updater);
        let files = generate(CodegenBackend::Rust, &table, &columns(list));
        let service = file(&files, "demoorder/service.rs");
        let clone = service
            .find("updater: Set(operator.clone()),")
            .unwrap_or_else(|| panic!("{service}"));
        let moved = service
            .find("creator: Set(operator),")
            .unwrap_or_else(|| panic!("{service}"));
        assert!(clone < moved, "{service}");

        let mut only_updater = order_columns();
        only_updater.retain(|c| c.name != "creator");
        let files = generate(CodegenBackend::Rust, &table, &columns(only_updater));
        let service = file(&files, "demoorder/service.rs");
        assert!(service.contains("updater: Set(operator),"), "{service}");
        assert!(!service.contains("operator.clone()"), "{service}");
    }

    /// 设了字典类型的响应字段导出 label（`DictConvert`）：路由要求 `Option<Dicts>`，一次加载用到的字典类型；
    /// 字典列为 Double 时不在范围。
    #[test]
    fn export_dict_columns() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let mut list = columns(order_columns());
        for (column, dict) in [
            ("status", "infra_status"),
            ("type", "infra_type"),
            ("buyer_id", "infra_status"),
        ] {
            list.iter_mut()
                .find(|c| c.column_name.as_deref() == Some(column))
                .unwrap()
                .dict_type = Some(dict.to_owned());
        }
        let files = generate(CodegenBackend::Rust, &table, &list);
        let handler = file(&files, "demoorder/handler.rs");
        for snippet in [
            "    Option<Dicts>: FromRef<S>,",
            "    State(dicts): State<Option<Dicts>>,",
            ".load(&[\"infra_status\", \"infra_type\"])",
            "dict.cell(\"infra_status\", Some(m.status)),",
            "dict.cell(\"infra_type\", m.r#type),",
            "dict.cell(\"infra_status\", m.buyer_id),",
            "use yudao_framework::{Error, Result};",
        ] {
            assert!(handler.contains(snippet), "{snippet}:\n{handler}");
        }
        assert!(file(&files, "demoorder/mod.rs").contains("`Option<Dicts>`"));

        // 只有逻辑删除列设了字典：不生成字段、不导出，也不加载字典（R1-NEON-01）
        let mut only_deleted = columns(order_columns());
        let deleted = only_deleted
            .iter_mut()
            .find(|c| c.column_name.as_deref() == Some("deleted"))
            .unwrap();
        deleted.dict_type = Some("infra_boolean_string".to_owned());
        deleted.list_operation_result = Some(true);
        let files = generate(CodegenBackend::Rust, &table, &only_deleted);
        let handler = file(&files, "demoorder/handler.rs");
        assert!(!handler.contains("Dicts"), "{handler}");
        assert!(!handler.contains("dict."), "{handler}");

        list.iter_mut()
            .find(|c| c.column_name.as_deref() == Some("amount"))
            .unwrap()
            .dict_type = Some("infra_amount".to_owned());
        assert!(java_backend(&generate(CodegenBackend::Rust, &table, &list)));
    }

    /// `deleted` 是整数列（PostgreSQL `int2`、MySQL `tinyint`）时按 0、1 比较与写入，布尔列（`BIT`）按布尔。
    #[test]
    fn deleted_flag_follows_column_type() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let mut list = order_columns();
        let deleted = list.iter_mut().find(|c| c.name == "deleted").unwrap();
        deleted.data_type = "SMALLINT";
        deleted.java_type = "Integer";
        let files = generate(CodegenBackend::Rust, &table, &columns(list));
        let repo = file(&files, "demoorder/repo.rs");
        for snippet in [
            "use yudao_framework::db::{mark_deleted, not_deleted};",
            ".filter(not_deleted(Entity))",
            "let mut update = mark_deleted(Entity::update_many());",
        ] {
            assert!(repo.contains(snippet), "{snippet}:\n{repo}");
        }
        assert!(!repo.contains("_bool"), "{repo}");
    }

    /// 按主键逻辑删除只填表里实际有的审计列；物理删除、没有审计列的逻辑删除表不填（`deleteById` 的更新填充
    /// 只作用于逻辑删除的更新语句）。
    #[test]
    fn delete_fill_follows_audit_columns() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let only = |names: &[&str]| {
            let mut list = order_columns();
            list.retain(|c| !names.contains(&c.name));
            generate(CodegenBackend::Rust, &table, &columns(list))
        };
        // 有 update_time 没有 updater：只写 update_time，删除签名不带 operator
        let files = only(&["creator", "updater"]);
        let repo = file(&files, "demoorder/repo.rs");
        assert!(
            repo.contains("update = update.col_expr(\n        Column::UpdateTime,"),
            "{repo}"
        );
        assert!(!repo.contains("Column::Updater"), "{repo}");
        assert!(
            !file(&files, "demoorder/service.rs")
                .contains("operator: Option<String>,\n    id: i64"),
            "{repo}"
        );
        // 有 updater 没有 update_time：只写 updater
        let files = only(&["update_time"]);
        let repo = file(&files, "demoorder/repo.rs");
        let delete =
            &repo[repo.find("fn delete_by_ids").unwrap()..repo.find("fn select_page").unwrap()];
        assert!(delete.contains("Column::Updater"), "{delete}");
        assert!(!delete.contains("UpdateTime"), "{delete}");
        // 没有审计列的逻辑删除：保持原来的一条语句
        let files = only(&["creator", "updater", "update_time"]);
        let repo = file(&files, "demoorder/repo.rs");
        assert!(
            repo.contains("    mark_deleted_bool(Entity::update_many())\n        .filter("),
            "{repo}"
        );
        assert!(!repo.contains("let mut update = mark_deleted"), "{repo}");
        // 物理删除（没有 deleted 列）：有审计列也不填
        let files = only(&["deleted"]);
        let repo = file(&files, "demoorder/repo.rs");
        let delete =
            &repo[repo.find("fn delete_by_ids").unwrap()..repo.find("fn select_page").unwrap()];
        assert!(delete.contains("Entity::delete_many()"), "{delete}");
        assert!(!delete.contains("Updater"), "{delete}");
        let service = file(&files, "demoorder/service.rs");
        assert!(
            !service.contains("operator: Option<String>,\n    id: i64"),
            "{service}"
        );
        let handler = file(&files, "demoorder/handler.rs");
        assert!(!handler.contains("auth.operator()"), "{handler}");
    }

    /// 日期（`LocalDate`）与日期时间（`LocalDateTime`）在请求体、响应、查询串上的格式分开处理（R1-GLM-03）：
    /// 请求体里 `LocalDate` 走 Jackson `LocalDateDeserializer`（`jackson::local_date`：数组、ISO 字符串等），
    /// `LocalDateTime` 按 `TimestampLocalDateTimeDeserializer` 解析毫秒时间戳、日期时间字符串；响应里 `LocalDate` 是 `[年,月,日]`
    /// （`JsonDate`），`LocalDateTime` 是毫秒时间戳；查询串里两者各用 `prop_date*`、`prop_datetime*` 解析。
    #[test]
    fn date_and_datetime_formats_are_separate() {
        let table = table("infra_demo_plain", "demoplain", "DemoPlain");
        let list = vec![
            col("id", "BIGINT", "Long", false),
            query(col("visit_date", "DATE", "LocalDate", false), "="),
            query(col("leave_date", "DATE", "LocalDate", true), "BETWEEN"),
            query(
                col("paid_at", "TIMESTAMP", "LocalDateTime", true),
                "BETWEEN",
            ),
            query(col("seen_at", "TIMESTAMP", "LocalDateTime", false), "="),
        ];
        let files = generate(CodegenBackend::Rust, &table, &columns(list));
        let dto = file(&files, "demoplain/dto.rs");
        let save = &dto
            [dto.find("struct DemoPlainSaveReqVo").unwrap()..dto.find("impl Validate").unwrap()];
        for field in [
            "visit_date: Option<JsonDate>",
            "leave_date: Option<JsonDate>",
        ] {
            let at = save
                .find(field)
                .unwrap_or_else(|| panic!("{field}:\n{save}"));
            assert!(
                save[..at].ends_with(
                    "#[serde(default, deserialize_with = \"jackson::local_date\")]\n    pub "
                ),
                "{field}:\n{save}"
            );
        }
        for field in [
            "paid_at: Option<JsonDateTime>",
            "seen_at: Option<JsonDateTime>",
        ] {
            let at = save
                .find(field)
                .unwrap_or_else(|| panic!("{field}:\n{save}"));
            assert!(
                save[..at].ends_with("jackson::local_date_time\")]\n    pub "),
                "{field}:\n{save}"
            );
        }
        for snippet in [
            "pub visit_date: Option<NaiveDate>,",
            "pub leave_date: [Option<NaiveDate>; 2],",
            "pub paid_at: [Option<NaiveDateTime>; 2],",
            "pub seen_at: Option<NaiveDateTime>,",
            "pub visit_date: JsonDate,",
            "pub leave_date: Option<JsonDate>,",
            "pub paid_at: Option<JsonDateTime>,",
            "pub seen_at: JsonDateTime,",
            "visit_date: JsonDate(m.visit_date),",
            "leave_date: m.leave_date.map(JsonDate),",
            "paid_at: m.paid_at.map(JsonDateTime),",
            "seen_at: JsonDateTime(m.seen_at),",
            "use chrono::{NaiveDate, NaiveDateTime};",
            "use yudao_framework::common::util::time::{JsonDate, JsonDateTime};",
            "use yudao_framework::common::pojo::PageParam;",
            "use yudao_framework::web::jackson;",
        ] {
            assert!(dto.contains(snippet), "{snippet}:\n{dto}");
        }
        let handler = file(&files, "demoplain/handler.rs");
        for snippet in [
            "visit_date: params.prop_date(\"visitDate\")?,",
            "leave_date: params.prop_date_range(\"leaveDate\")?,",
            "paid_at: params.prop_datetime_range(\"paidAt\")?,",
            "seen_at: params.prop_datetime(\"seenAt\")?,",
        ] {
            assert!(handler.contains(snippet), "{snippet}:\n{handler}");
        }
    }

    /// PostgreSQL 按实际列类型确认：与 Rust 类型相符时照常生成；枚举（元数据为 VARCHAR）、`timestamptz`（TIMESTAMP）、
    /// `bit(1)`（BIT）、域、读不到类型、列已不在表里时输出 Java 后端。
    #[test]
    fn postgres_actual_types_gate_rust_backend() {
        let table = table("infra_demo_order", "demoorder", "DemoOrder");
        let cols = columns(order_columns());
        let actual = |overrides: &[(&str, &str, &str)]| {
            let mut list: Vec<(String, String, String)> = [
                ("order_no", "int8"),
                ("title", "varchar"),
                ("status", "int2"),
                ("ship_date", "date"),
                ("paid", "bool"),
                ("amount", "float8"),
                ("type", "text"),
                ("buyer_id", "int8"),
                ("creator", "varchar"),
                ("create_time", "timestamp"),
                ("updater", "varchar"),
                ("update_time", "timestamp"),
                ("deleted", "bool"),
                ("tenant_id", "int8"),
            ]
            .iter()
            .map(|(n, t)| ((*n).to_owned(), (*t).to_owned(), "b".to_owned()))
            .collect();
            for (name, type_name, typtype) in overrides {
                let entry = list.iter_mut().find(|(n, _, _)| n == name).unwrap();
                *entry = ((*name).into(), (*type_name).into(), (*typtype).into());
            }
            list
        };
        let rust = |source: SourceTypes| {
            !java_backend(&generate_with(CodegenBackend::Rust, &table, &cols, &source))
        };
        let pg = |overrides: &[(&str, &str, &str)]| SourceTypes::Postgres(actual(overrides));
        assert!(rust(pg(&[])));
        assert!(!rust(pg(&[("type", "order_kind", "e")])));
        assert!(!rust(pg(&[("create_time", "timestamptz", "b")])));
        assert!(!rust(pg(&[("paid", "bit", "b")])));
        // 元数据为 BIT 的 deleted 按布尔比较，实际是 int2 时不符
        assert!(!rust(pg(&[("deleted", "int2", "b")])));
        assert!(!rust(pg(&[("title", "short_text", "d")])));
        assert!(!rust(pg(&[("amount", "money", "b")])));
        // 列已不在表里（生成配置未同步）
        let mut missing = actual(&[]);
        missing.retain(|(n, _, _)| n != "title");
        assert!(!rust(SourceTypes::Postgres(missing)));
        assert!(!rust(SourceTypes::Unavailable("连接失败".into())));
        // 整数型 deleted（SMALLINT）对应 int2
        let mut list = order_columns();
        let deleted = list.iter_mut().find(|c| c.name == "deleted").unwrap();
        deleted.data_type = "SMALLINT";
        deleted.java_type = "Integer";
        let files = generate_with(
            CodegenBackend::Rust,
            &table,
            &columns(list),
            &pg(&[("deleted", "int2", "b")]),
        );
        assert!(!java_backend(&files));
    }

    fn java_backend(files: &[(String, String)]) -> bool {
        files
            .iter()
            .any(|(path, _)| path.ends_with("ServiceImpl.java"))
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
        // 开启导入：Vue 页与菜单 SQL 带导入按钮，后端整体回到 Java
        let settings = CodegenSettings {
            backend: CodegenBackend::Rust,
            import_enable: true,
            ..CodegenSettings::default()
        };
        let order = columns(order_columns());
        let input = GenerateInput {
            db_type: "MYSQL",
            table: &table,
            columns: &order,
            sub_tables: &[],
            sub_columns_list: &[],
            source_types: &SourceTypes::Unchecked,
        };
        let files = execute(&settings, &input).unwrap();
        assert!(java_backend(&files));
        assert!(file(&files, "index.vue").contains(":import']"));
        assert!(
            files
                .iter()
                .any(|(path, _)| path.ends_with("ImportExcelVO.java"))
        );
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
        // 类名去掉模块前缀后以数字开头（结构体名不合法）、含非 ASCII 字符、小写开头；字母开头带数字的照常生成
        for class_name in ["Infra3dOrder", "3dOrder", "Demo订单", "demoOrder"] {
            let mut renamed = table.clone();
            renamed.class_name = Some(class_name.to_owned());
            assert!(
                java_backend(&generate(
                    CodegenBackend::Rust,
                    &renamed,
                    &columns(order_columns())
                )),
                "{class_name}"
            );
        }
        let mut renamed = table.clone();
        renamed.class_name = Some("InfraOrder3d".to_owned());
        let files = generate(CodegenBackend::Rust, &renamed, &columns(order_columns()));
        assert!(file(&files, "demoorder/dto.rs").contains("pub(super) struct Order3dSaveReqVo {"));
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
