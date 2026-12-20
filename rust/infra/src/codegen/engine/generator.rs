//! 代码生成引擎，对应 Java `CodegenEngine`（boot 项目：`cloudEnable=false`，JDK 17：`jakartaEnable=true`）。
//!
//! 模板清单与输出路径、模板过滤规则、绑定变量、`prettyCode` 后处理逐项对应 Java；输出顺序同 Java 的
//! `LinkedHashMap`：后端模板在前，前端模板在后，子表模板按子表顺序展开。
//!
//! 后端默认输出 Rust 原生代码（[`CodegenBackend::Rust`]，`codegen/rust/*.vm`，范围与模板数据见
//! `codegen::engine::rust`）：表在范围内时用 Rust 文件替换 Java 后端文件，菜单 SQL 与前端文件不变；不在范围内的表
//! （树表、主子表、`BigDecimal` 等字段）照旧输出 Java 后端文件。[`CodegenBackend::Java`] 只输出 Java 后端。

use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::sync::{LazyLock, OnceLock};

use regex::Regex;

use super::rust::{self as rust_backend, Names, SourceTypes};
use super::velocity::{Engine, Object, Value};
use crate::codegen::meta::model::{
    ColumnData, EnumValue, Helper, SceneValue, TableData, column_values, scene_of,
};
use crate::codegen::meta::naming::{
    count, equals_ignore_case, lower_first, remove_line_contains, remove_prefix, to_symbol_case,
    to_underline_case, upper_first,
};
use crate::enums::error_code::{
    CODEGEN_MASTER_TABLE_FIELD_DUPLICATE, CODEGEN_MASTER_TABLE_NAME_DUPLICATE,
};
use crate::enums::{codegen_template_type, codegen_vo_type};

mod templates {
    include!(concat!(env!("OUT_DIR"), "/codegen_templates.rs"));
}

/// 解析好的全部模板（首次使用时解析，模板随二进制编译进来）。
fn velocity() -> &'static Engine {
    static ENGINE: OnceLock<Engine> = OnceLock::new();
    ENGINE.get_or_init(|| {
        Engine::new(templates::TEMPLATES.iter().copied())
            .unwrap_or_else(|error| panic!("代码生成模板解析失败：{error}"))
    })
}

/// 后端代码的语言。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum CodegenBackend {
    /// Rust 原生代码（Axum + SeaORM），不在 Rust 生成范围的表照旧输出 Java 后端文件。
    #[default]
    Rust,
    /// Java 原版后端文件（与 Java `CodegenEngine` 逐字节一致）。
    Java,
}

impl CodegenBackend {
    /// 配置值 `rust`、`java`（大小写不敏感）。
    pub fn parse(value: &str) -> Option<Self> {
        match value.trim().to_ascii_lowercase().as_str() {
            "rust" => Some(Self::Rust),
            "java" => Some(Self::Java),
            _ => None,
        }
    }
}

/// 代码生成配置，对应 Java `yudao.codegen.*`（`CodegenProperties`）。
#[derive(Debug, Clone)]
pub struct CodegenSettings {
    /// 后端代码的语言，默认 Rust。
    pub backend: CodegenBackend,
    /// 生成代码的基础包名，Java 默认取 `yudao.info.base-package`（`cn.iocoder.yudao`）。
    pub base_package: String,
    /// 新导入表的前端类型，默认 20（Vue3 Element Plus）。
    pub front_type: i32,
    /// VO 类型：10 生成 VO，20 直接用 DO。
    pub vo_type: i32,
    /// 是否生成批量删除接口。
    pub delete_batch_enable: bool,
    /// 是否生成单元测试。
    pub unit_test_enable: bool,
    /// 是否生成 Excel 导入。
    pub import_enable: bool,
}

impl Default for CodegenSettings {
    fn default() -> Self {
        Self {
            backend: CodegenBackend::Rust,
            base_package: "cn.iocoder.yudao".into(),
            front_type: 20,
            vo_type: 10,
            delete_batch_enable: true,
            unit_test_enable: false,
            import_enable: false,
        }
    }
}

/// 生成失败的原因：业务异常（带占位参数）或 Java 侧的运行时异常（返回 500）。
#[derive(Debug)]
pub(crate) enum GenerateError {
    Service(yudao_framework::ErrorCode, String),
    Internal(String),
}

/// 后端模板（顺序即输出顺序），路径已按 boot 项目去掉 `-api`/`-server` 子模块。
const SERVER_TEMPLATES: &[(&str, &str)] = &[
    (
        "codegen/java/controller/vo/pageReqVO.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/controller/${sceneEnum.basePackage}/${table.businessName}/vo/${sceneEnum.prefixClass}${table.className}PageReqVO.java",
    ),
    (
        "codegen/java/controller/vo/listReqVO.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/controller/${sceneEnum.basePackage}/${table.businessName}/vo/${sceneEnum.prefixClass}${table.className}ListReqVO.java",
    ),
    (
        "codegen/java/controller/vo/respVO.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/controller/${sceneEnum.basePackage}/${table.businessName}/vo/${sceneEnum.prefixClass}${table.className}RespVO.java",
    ),
    (
        "codegen/java/controller/vo/saveReqVO.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/controller/${sceneEnum.basePackage}/${table.businessName}/vo/${sceneEnum.prefixClass}${table.className}SaveReqVO.java",
    ),
    (
        "codegen/java/controller/vo/importExcelVO.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/controller/${sceneEnum.basePackage}/${table.businessName}/vo/${sceneEnum.prefixClass}${table.className}ImportExcelVO.java",
    ),
    (
        "codegen/java/controller/vo/importRespVO.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/controller/${sceneEnum.basePackage}/${table.businessName}/vo/${sceneEnum.prefixClass}${table.className}ImportRespVO.java",
    ),
    (
        "codegen/java/controller/controller.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/controller/${sceneEnum.basePackage}/${table.businessName}/${sceneEnum.prefixClass}${table.className}Controller.java",
    ),
    (
        "codegen/java/dal/do.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/dal/dataobject/${table.businessName}/${table.className}DO.java",
    ),
    (
        "codegen/java/dal/do_sub.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/dal/dataobject/${table.businessName}/${subTable.className}DO.java",
    ),
    (
        "codegen/java/dal/mapper.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/dal/mysql/${table.businessName}/${table.className}Mapper.java",
    ),
    (
        "codegen/java/dal/mapper_sub.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/dal/mysql/${table.businessName}/${subTable.className}Mapper.java",
    ),
    (
        "codegen/java/dal/mapper.xml.vm",
        "yudao-module-${table.moduleName}/src/main/resources/mapper/${table.businessName}/${table.className}Mapper.xml",
    ),
    (
        "codegen/java/service/serviceImpl.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/service/${table.businessName}/${table.className}ServiceImpl.java",
    ),
    (
        "codegen/java/service/service.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/service/${table.businessName}/${table.className}Service.java",
    ),
    (
        "codegen/java/test/serviceTest.vm",
        "yudao-module-${table.moduleName}/src/test/java/${basePackage}/module/${table.moduleName}/service/${table.businessName}/${table.className}ServiceImplTest.java",
    ),
    (
        "codegen/java/enums/errorcode.vm",
        "yudao-module-${table.moduleName}/src/main/java/${basePackage}/module/${table.moduleName}/enums/ErrorCodeConstants_手动操作.java",
    ),
    ("codegen/sql/sql.vm", "sql/sql.sql"),
    ("codegen/sql/h2.vm", "sql/h2.sql"),
];

/// Rust 原生后端模板，路径按 rust/AGENTS.md 第 3 节的功能目录。菜单 SQL（`codegen/sql/sql.vm`）随后输出。
const RUST_SERVER_TEMPLATES: &[(&str, &str)] = &[
    (
        "codegen/rust/mod.rs.vm",
        "rust/${table.moduleName}/src/${table.businessName}/mod.rs",
    ),
    (
        "codegen/rust/handler.rs.vm",
        "rust/${table.moduleName}/src/${table.businessName}/handler.rs",
    ),
    (
        "codegen/rust/dto.rs.vm",
        "rust/${table.moduleName}/src/${table.businessName}/dto.rs",
    ),
    (
        "codegen/rust/service.rs.vm",
        "rust/${table.moduleName}/src/${table.businessName}/service.rs",
    ),
    (
        "codegen/rust/repo.rs.vm",
        "rust/${table.moduleName}/src/${table.businessName}/repo.rs",
    ),
    (
        "codegen/rust/entity.rs.vm",
        "rust/${table.moduleName}/src/entity/${table.businessName}.rs",
    ),
    (
        "codegen/rust/error_code.rs.vm",
        "rust/${table.moduleName}/src/error_code_手动操作.rs",
    ),
    ("codegen/sql/sql.vm", "sql/sql.sql"),
];

const VUE2: &str = "yudao-ui-${sceneEnum.basePackage}-vue2/src/";
const VUE3: &str = "yudao-ui-${sceneEnum.basePackage}-vue3/src/";
const UNIAPP: &str = "yudao-ui-${sceneEnum.basePackage}-uniapp/src/";
const VBEN: &str = "yudao-ui-${sceneEnum.basePackage}-vben/src/";
const VIEWS: &str = "views/${table.moduleName}/${table.businessName}/";
const API: &str = "api/${table.moduleName}/${table.businessName}/";
const PAGES: &str = "pages-${table.moduleName}/${table.businessName}/";

/// 前端模板：（模板、目录前缀、相对路径），顺序同 Java `FRONT_TEMPLATES` 的插入顺序。
fn front_templates(front_type: i32) -> Vec<(String, String)> {
    fn entry(template: &str, root: &str, middle: &str, file: &str) -> (String, String) {
        (template.to_owned(), format!("{root}{middle}{file}"))
    }
    fn vben5(dir: &str, schema: bool) -> Vec<(String, String)> {
        let t = |path: &str| format!("codegen/{dir}/{path}.vm");
        let mut list = Vec::new();
        if schema {
            list.push(entry(&t("views/data.ts"), VBEN, VIEWS, "data.ts"));
        }
        list.extend([
            entry(&t("views/index.vue"), VBEN, VIEWS, "index.vue"),
            entry(&t("views/form.vue"), VBEN, VIEWS, "modules/form.vue"),
            entry(
                &t("views/import.vue"),
                VBEN,
                VIEWS,
                "modules/import-form.vue",
            ),
            entry(&t("api/api.ts"), VBEN, API, "index.ts"),
        ]);
        for (sub, kind) in [
            ("form_sub_normal", "form"),
            ("form_sub_inner", "form"),
            ("form_sub_erp", "form"),
            ("list_sub_inner", "list"),
            ("list_sub_erp", "list"),
        ] {
            list.push(entry(
                &t(&format!("views/modules/{sub}.vue")),
                VBEN,
                VIEWS,
                &format!("modules/${{subSimpleClassName_strikeCase}}-{kind}.vue"),
            ));
        }
        list
    }
    match front_type {
        10 => {
            let t = |path: &str| format!("codegen/vue/{path}.vm");
            vec![
                entry(&t("views/index.vue"), VUE2, VIEWS, "index.vue"),
                entry(&t("api/api.js"), VUE2, API, "index.js"),
                entry(
                    &t("views/form.vue"),
                    VUE2,
                    VIEWS,
                    "${simpleClassName}Form.vue",
                ),
                entry(
                    &t("views/components/form_sub_normal.vue"),
                    VUE2,
                    VIEWS,
                    "components/${subSimpleClassName}Form.vue",
                ),
                entry(
                    &t("views/components/form_sub_inner.vue"),
                    VUE2,
                    VIEWS,
                    "components/${subSimpleClassName}Form.vue",
                ),
                entry(
                    &t("views/components/form_sub_erp.vue"),
                    VUE2,
                    VIEWS,
                    "components/${subSimpleClassName}Form.vue",
                ),
                entry(
                    &t("views/components/list_sub_inner.vue"),
                    VUE2,
                    VIEWS,
                    "components/${subSimpleClassName}List.vue",
                ),
                entry(
                    &t("views/components/list_sub_erp.vue"),
                    VUE2,
                    VIEWS,
                    "components/${subSimpleClassName}List.vue",
                ),
            ]
        }
        20 => {
            let t = |path: &str| format!("codegen/vue3/{path}.vm");
            vec![
                entry(&t("views/index.vue"), VUE3, VIEWS, "index.vue"),
                entry(
                    &t("views/form.vue"),
                    VUE3,
                    VIEWS,
                    "${simpleClassName}Form.vue",
                ),
                entry(
                    &t("views/import.vue"),
                    VUE3,
                    VIEWS,
                    "${simpleClassName}ImportForm.vue",
                ),
                entry(
                    &t("views/components/form_sub_normal.vue"),
                    VUE3,
                    VIEWS,
                    "components/${subSimpleClassName}Form.vue",
                ),
                entry(
                    &t("views/components/form_sub_inner.vue"),
                    VUE3,
                    VIEWS,
                    "components/${subSimpleClassName}Form.vue",
                ),
                entry(
                    &t("views/components/form_sub_erp.vue"),
                    VUE3,
                    VIEWS,
                    "components/${subSimpleClassName}Form.vue",
                ),
                entry(
                    &t("views/components/list_sub_inner.vue"),
                    VUE3,
                    VIEWS,
                    "components/${subSimpleClassName}List.vue",
                ),
                entry(
                    &t("views/components/list_sub_erp.vue"),
                    VUE3,
                    VIEWS,
                    "components/${subSimpleClassName}List.vue",
                ),
                entry(&t("api/api.ts"), VUE3, API, "index.ts"),
            ]
        }
        60 => {
            let t = |path: &str| format!("codegen/vue3_admin_uniapp/{path}.vm");
            vec![
                entry(&t("api/api.ts"), UNIAPP, API, "index.ts"),
                entry(&t("views/index.vue"), UNIAPP, PAGES, "index.vue"),
                entry(
                    &t("components/search-form.vue"),
                    UNIAPP,
                    PAGES,
                    "components/search-form.vue",
                ),
                entry(&t("views/form/index.vue"), UNIAPP, PAGES, "form/index.vue"),
                entry(
                    &t("views/detail/index.vue"),
                    UNIAPP,
                    PAGES,
                    "detail/index.vue",
                ),
                entry(&t("views/index_tree.vue"), UNIAPP, PAGES, "index.vue"),
                entry(
                    &t("components/breadcrumb_tree.vue"),
                    UNIAPP,
                    PAGES,
                    "components/breadcrumb.vue",
                ),
                entry(
                    &t("views/detail_master.vue"),
                    UNIAPP,
                    PAGES,
                    "detail/index.vue",
                ),
                entry(
                    &t("views/detail_erp.vue"),
                    UNIAPP,
                    PAGES,
                    "detail/index.vue",
                ),
                entry(
                    &t("views/form_sub_erp.vue"),
                    UNIAPP,
                    PAGES,
                    "${subSimpleClassName_strikeCase}/form/index.vue",
                ),
            ]
        }
        30 => {
            let t = |path: &str| format!("codegen/vue3_vben/{path}.vm");
            vec![
                entry(&t("views/data.ts"), VBEN, VIEWS, "${classNameVar}.data.ts"),
                entry(&t("views/index.vue"), VBEN, VIEWS, "index.vue"),
                entry(
                    &t("views/form.vue"),
                    VBEN,
                    VIEWS,
                    "${simpleClassName}Modal.vue",
                ),
                entry(&t("api/api.ts"), VBEN, API, "index.ts"),
            ]
        }
        40 => vben5("vue3_vben5_antd/schema", true),
        41 => vben5("vue3_vben5_antd/general", false),
        50 => vben5("vue3_vben5_ele/schema", true),
        51 => vben5("vue3_vben5_ele/general", false),
        42 => vben5("vue3_vben5_antdv_next/schema", true),
        43 => vben5("vue3_vben5_antdv_next/general", false),
        _ => Vec::new(),
    }
}

/// `getTemplates`：后端 + 前端，按配置去掉单测、VO 模板。`rust` 为真时后端用 Rust 原生模板。
fn templates(
    settings: &CodegenSettings,
    front_type: Option<i32>,
    rust: bool,
) -> Vec<(String, String)> {
    let server = if rust {
        RUST_SERVER_TEMPLATES
    } else {
        SERVER_TEMPLATES
    };
    let mut list: Vec<(String, String)> = server
        .iter()
        .filter(|(template, _)| {
            settings.unit_test_enable
                || !matches!(
                    *template,
                    "codegen/java/test/serviceTest.vm" | "codegen/sql/h2.vm"
                )
        })
        .filter(|(template, _)| {
            settings.vo_type == codegen_vo_type::VO
                || !matches!(
                    *template,
                    "codegen/java/controller/vo/respVO.vm"
                        | "codegen/java/controller/vo/saveReqVO.vm"
                )
        })
        .map(|(template, path)| ((*template).to_owned(), (*path).to_owned()))
        .collect();
    if let Some(front_type) = front_type {
        list.extend(front_templates(front_type));
    }
    list
}

/// 生成代码的输入。
pub(crate) struct GenerateInput<'a> {
    /// mybatis-plus `DbType` 的枚举名，如 `MYSQL`、`POSTGRE_SQL`。
    pub db_type: &'static str,
    pub table: &'a TableData,
    pub columns: &'a [ColumnData],
    /// 主表的子表（非主子表时为空）。
    pub sub_tables: &'a [TableData],
    pub sub_columns_list: &'a [Vec<ColumnData>],
    /// 数据源里表的实际列类型（Rust 原生后端按它确认能否读写）。
    pub source_types: &'a SourceTypes,
}

static GLOBAL_CLASS_NAMES: &[(&str, &str)] = &[
    (
        "CommonResultClassName",
        "cn.iocoder.yudao.framework.common.pojo.CommonResult",
    ),
    (
        "PageResultClassName",
        "cn.iocoder.yudao.framework.common.pojo.PageResult",
    ),
    (
        "PageParamClassName",
        "cn.iocoder.yudao.framework.common.pojo.PageParam",
    ),
    (
        "DictFormatClassName",
        "cn.iocoder.yudao.framework.excel.core.annotations.DictFormat",
    ),
    (
        "BaseDOClassName",
        "cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO",
    ),
    (
        "QueryWrapperClassName",
        "cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX",
    ),
    (
        "BaseMapperClassName",
        "cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX",
    ),
    (
        "ServiceExceptionUtilClassName",
        "cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil",
    ),
    (
        "DateUtilsClassName",
        "cn.iocoder.yudao.framework.common.util.date.DateUtils",
    ),
    (
        "ExcelUtilsClassName",
        "cn.iocoder.yudao.framework.excel.core.util.ExcelUtils",
    ),
    (
        "LocalDateTimeUtilsClassName",
        "cn.iocoder.yudao.framework.common.util.date.LocalDateTimeUtils",
    ),
    (
        "ObjectUtilsClassName",
        "cn.iocoder.yudao.framework.common.util.object.ObjectUtils",
    ),
    (
        "DictConvertClassName",
        "cn.iocoder.yudao.framework.excel.core.convert.DictConvert",
    ),
    (
        "ApiAccessLogClassName",
        "cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog",
    ),
    (
        "OperateTypeEnumClassName",
        "cn.iocoder.yudao.framework.apilog.core.enums.OperateTypeEnum",
    ),
    (
        "BeanUtils",
        "cn.iocoder.yudao.framework.common.util.object.BeanUtils",
    ),
    (
        "CollectionUtilsClassName",
        "cn.iocoder.yudao.framework.common.util.collection.CollectionUtils",
    ),
    (
        "JacksonTypeHandlerClassName",
        "com.baomidou.mybatisplus.extension.handlers.JacksonTypeHandler",
    ),
    (
        "JsonUtilsClassName",
        "cn.iocoder.yudao.framework.common.util.json.JsonUtils",
    ),
];

/// `CodegenBuilder.BASE_DO_FIELDS`。
pub(crate) const BASE_DO_FIELDS: [&str; 6] = [
    "createTime",
    "updateTime",
    "creator",
    "updater",
    "deleted",
    "tenantId",
];

/// 绑定变量与路径替换用到的派生值。
struct Bindings {
    map: HashMap<String, Value>,
    scene: Option<Rc<SceneValue>>,
    simple_class_name: String,
    class_name_var: String,
    sub_simple_class_names: Vec<String>,
    sub_simple_class_name_strike_cases: Vec<String>,
}

fn npe(what: &str) -> GenerateError {
    GenerateError::Internal(format!("NullPointerException: {what}"))
}

fn text(value: &Option<String>) -> &str {
    value.as_deref().unwrap_or_default()
}

/// `initBindingMap`。
fn init_bindings(
    settings: &CodegenSettings,
    input: &GenerateInput<'_>,
    columns: &[Rc<ColumnData>],
    sub_tables: &[Rc<TableData>],
    sub_columns_list: &[Vec<Rc<ColumnData>>],
) -> Result<Bindings, GenerateError> {
    let table = input.table;
    let mut map: HashMap<String, Value> = HashMap::new();
    let put = |map: &mut HashMap<String, Value>, key: &str, value: Value| {
        map.insert(key.to_owned(), value);
    };
    // 全局变量
    put(&mut map, "basePackage", Value::str(&settings.base_package));
    put(
        &mut map,
        "baseFrameworkPackage",
        Value::str(format!("{}.framework", settings.base_package)),
    );
    put(&mut map, "jakartaPackage", Value::str("jakarta"));
    put(&mut map, "voType", Value::Int(settings.vo_type.into()));
    put(
        &mut map,
        "deleteBatchEnable",
        Value::Bool(settings.delete_batch_enable),
    );
    put(
        &mut map,
        "importEnable",
        Value::Bool(settings.import_enable),
    );
    for (key, class) in GLOBAL_CLASS_NAMES {
        put(&mut map, key, Value::str(class));
    }
    put(
        &mut map,
        "baseDOFields",
        Value::list(BASE_DO_FIELDS.iter().map(Value::str).collect()),
    );
    put(&mut map, "codegenHelper", Value::Obj(Rc::new(Helper)));
    // 本次生成
    put(
        &mut map,
        "dbType",
        Value::Obj(Rc::new(EnumValue {
            name: input.db_type,
        })),
    );
    let table_value: Rc<dyn Object> = Rc::new(table.clone());
    put(&mut map, "table", Value::Obj(table_value));
    put(&mut map, "columns", column_values(columns));
    put(
        &mut map,
        "primaryColumn",
        columns
            .iter()
            .find(|c| c.primary_key == Some(true))
            .map_or(Value::Null, |c| Value::Obj(c.clone() as Rc<dyn Object>)),
    );
    let scene = scene_of(table.scene).map(Rc::new);
    put(
        &mut map,
        "sceneEnum",
        scene
            .clone()
            .map_or(Value::Null, |s| Value::Obj(s as Rc<dyn Object>)),
    );
    let class_name = table.class_name.clone().ok_or_else(|| npe("className"))?;
    let module_name = text(&table.module_name);
    let simple_class_name = if equals_ignore_case(&class_name, module_name) {
        class_name.clone()
    } else {
        remove_prefix(&class_name, &upper_first(module_name))
    };
    let class_name_var = lower_first(&simple_class_name);
    put(&mut map, "simpleClassName", Value::str(&simple_class_name));
    put(
        &mut map,
        "simpleClassName_underlineCase",
        Value::str(to_underline_case(&simple_class_name)),
    );
    put(&mut map, "classNameVar", Value::str(&class_name_var));
    let strike_case = to_symbol_case(&simple_class_name, '-');
    put(
        &mut map,
        "simpleClassName_strikeCase",
        Value::str(&strike_case),
    );
    put(
        &mut map,
        "permissionPrefix",
        Value::str(format!(
            "{}:{strike_case}",
            table.module_name.as_deref().unwrap_or("null")
        )),
    );

    // 树表
    if table.template_type == Some(codegen_template_type::TREE) {
        for (key, id) in [
            ("treeParentColumn", table.tree_parent_column_id),
            ("treeNameColumn", table.tree_name_column_id),
        ] {
            let found = columns
                .iter()
                .find(|c| c.id == id)
                .ok_or_else(|| npe(key))?;
            put(&mut map, key, Value::Obj(found.clone() as Rc<dyn Object>));
            let field = found.java_field.as_deref().ok_or_else(|| npe(key))?;
            put(
                &mut map,
                &format!("{key}_javaField_underlineCase"),
                Value::str(to_underline_case(field)),
            );
        }
    }

    // 主子表
    let mut sub_simple_class_names = Vec::new();
    let mut sub_simple_class_name_strike_cases = Vec::new();
    if !sub_tables.is_empty() {
        put(
            &mut map,
            "subTables",
            Value::list(
                sub_tables
                    .iter()
                    .map(|t| Value::Obj(t.clone() as Rc<dyn Object>))
                    .collect(),
            ),
        );
        put(
            &mut map,
            "subColumnsList",
            Value::list(sub_columns_list.iter().map(|c| column_values(c)).collect()),
        );
        let mut sub_primary_columns = Vec::new();
        let mut sub_join_columns = Vec::new();
        let mut sub_join_strike_cases = Vec::new();
        let mut sub_class_name_vars = Vec::new();
        let mut underline_cases = Vec::new();
        let mut master_symbols: HashSet<String> = HashSet::from([simple_class_name.clone()]);
        let merge_fields = matches!(
            table.template_type,
            Some(codegen_template_type::MASTER_NORMAL | codegen_template_type::MASTER_INNER)
        );
        let mut master_field_symbols: HashSet<Option<String>> = HashSet::new();
        if merge_fields {
            master_field_symbols.extend(columns.iter().map(|c| c.java_field.clone()));
        }
        for (index, sub_table) in sub_tables.iter().enumerate() {
            let sub_columns = sub_columns_list.get(index).map_or(&[][..], Vec::as_slice);
            sub_primary_columns.push(
                sub_columns
                    .iter()
                    .find(|c| c.primary_key == Some(true))
                    .map_or(Value::Null, |c| Value::Obj(c.clone() as Rc<dyn Object>)),
            );
            let join = sub_columns
                .iter()
                .find(|c| c.id == sub_table.sub_join_column_id)
                .ok_or_else(|| npe("subJoinColumn"))?;
            sub_join_columns.push(Value::Obj(join.clone() as Rc<dyn Object>));
            let join_field = join.java_field.as_deref().ok_or_else(|| npe("javaField"))?;
            sub_join_strike_cases.push(Value::str(to_symbol_case(join_field, '-')));
            let sub_class_name = sub_table
                .class_name
                .as_deref()
                .ok_or_else(|| npe("className"))?;
            let sub_simple =
                remove_prefix(sub_class_name, &upper_first(text(&sub_table.module_name)));
            if !master_symbols.insert(sub_simple.clone()) {
                return Err(GenerateError::Service(
                    CODEGEN_MASTER_TABLE_NAME_DUPLICATE,
                    sub_simple,
                ));
            }
            let sub_var = lower_first(&sub_simple);
            let field_name = format!(
                "{sub_var}{}",
                if sub_table.sub_join_many == Some(true) {
                    "s"
                } else {
                    ""
                }
            );
            if merge_fields && !master_field_symbols.insert(Some(field_name.clone())) {
                return Err(GenerateError::Service(
                    CODEGEN_MASTER_TABLE_FIELD_DUPLICATE,
                    field_name,
                ));
            }
            underline_cases.push(Value::str(to_underline_case(&sub_simple)));
            sub_class_name_vars.push(Value::str(&sub_var));
            sub_simple_class_name_strike_cases.push(to_symbol_case(&sub_simple, '-'));
            sub_simple_class_names.push(sub_simple);
        }
        put(
            &mut map,
            "subPrimaryColumns",
            Value::list(sub_primary_columns),
        );
        put(&mut map, "subJoinColumns", Value::list(sub_join_columns));
        put(
            &mut map,
            "subJoinColumn_strikeCases",
            Value::list(sub_join_strike_cases),
        );
        put(
            &mut map,
            "subSimpleClassNames",
            Value::list(sub_simple_class_names.iter().map(Value::str).collect()),
        );
        put(
            &mut map,
            "simpleClassNameUnderlineCases",
            Value::list(underline_cases),
        );
        put(
            &mut map,
            "subClassNameVars",
            Value::list(sub_class_name_vars),
        );
        put(
            &mut map,
            "subSimpleClassName_strikeCases",
            Value::list(
                sub_simple_class_name_strike_cases
                    .iter()
                    .map(Value::str)
                    .collect(),
            ),
        );
    }

    // VO 变量
    if settings.vo_type == codegen_vo_type::VO {
        let prefix = scene.as_ref().ok_or_else(|| npe("sceneEnum"))?.prefix_class;
        put(
            &mut map,
            "saveReqVOClass",
            Value::str(format!("{prefix}{class_name}SaveReqVO")),
        );
        put(
            &mut map,
            "updateReqVOClass",
            Value::str(format!("{prefix}{class_name}SaveReqVO")),
        );
        put(
            &mut map,
            "respVOClass",
            Value::str(format!("{prefix}{class_name}RespVO")),
        );
        put(&mut map, "saveReqVOVar", Value::str("createReqVO"));
        put(&mut map, "updateReqVOVar", Value::str("updateReqVO"));
    } else if settings.vo_type == 20 {
        for key in ["saveReqVOClass", "updateReqVOClass", "respVOClass"] {
            put(&mut map, key, Value::str(format!("{class_name}DO")));
        }
        put(&mut map, "saveReqVOVar", Value::str(&class_name_var));
        put(&mut map, "updateReqVOVar", Value::str(&class_name_var));
    }
    Ok(Bindings {
        map,
        scene,
        simple_class_name,
        class_name_var,
        sub_simple_class_names,
        sub_simple_class_name_strike_cases,
    })
}

/// `formatFilePath`：普通字符串替换。
fn format_file_path(
    path: &str,
    settings: &CodegenSettings,
    bindings: &Bindings,
    table: &TableData,
    sub: Option<(&TableData, usize)>,
) -> Result<String, GenerateError> {
    let scene = bindings.scene.as_ref().ok_or_else(|| npe("sceneEnum"))?;
    let mut path = path
        .replace("${basePackage}", &settings.base_package.replace('.', "/"))
        .replace("${classNameVar}", &bindings.class_name_var)
        .replace("${simpleClassName}", &bindings.simple_class_name)
        .replace("${sceneEnum.prefixClass}", scene.prefix_class)
        .replace("${sceneEnum.basePackage}", scene.base_package)
        .replace("${table.moduleName}", text(&table.module_name))
        .replace("${table.businessName}", text(&table.business_name))
        .replace("${table.className}", text(&table.class_name));
    if let Some((sub_table, index)) = sub {
        path = path
            .replace("${subTable.moduleName}", text(&sub_table.module_name))
            .replace("${subTable.businessName}", text(&sub_table.business_name))
            .replace("${subTable.className}", text(&sub_table.class_name))
            .replace(
                "${subSimpleClassName}",
                &bindings.sub_simple_class_names[index],
            )
            .replace(
                "${subSimpleClassName_strikeCase}",
                &bindings.sub_simple_class_name_strike_cases[index],
            );
    }
    Ok(path)
}

/// `matchVue3AdminUniappTemplate`：uniapp 按表类型选择页面模板。
fn match_uniapp_template(template_type: Option<i32>, path: &str) -> bool {
    let tree = template_type == Some(codegen_template_type::TREE);
    let master_submit = matches!(
        template_type,
        Some(codegen_template_type::MASTER_NORMAL | codegen_template_type::MASTER_INNER)
    );
    let master_erp = template_type == Some(codegen_template_type::MASTER_ERP);
    if path.contains("_tree") {
        return tree;
    }
    if path.contains("detail_master") {
        return master_submit;
    }
    if path.contains("_erp") {
        return master_erp;
    }
    if tree && path.ends_with("views/index.vue.vm") {
        return false;
    }
    !(master_submit || master_erp) || !path.ends_with("views/detail/index.vue.vm")
}

static TRAILING_COMMA_BRACE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(",\r?\n}").expect("正则"));
static TRAILING_COMMA_INDENT_BRACE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(",\r?\n  }").expect("正则"));
static BLANK_LINE: LazyLock<Regex> = LazyLock::new(|| Regex::new("(?m)^[\t ]+$").expect("正则"));

/// `prettyCode`：生成后的统一格式处理（Rust 原生模板不处理）。
fn pretty_code(content: String, template: &str) -> String {
    if template.starts_with("codegen/rust/") {
        return content;
    }
    let mut content = content;
    if !template.contains("vben5") && !template.contains("vue3_admin_uniapp") {
        content = TRAILING_COMMA_BRACE
            .replace_all(&content, "\n}")
            .into_owned();
        content = TRAILING_COMMA_INDENT_BRACE
            .replace_all(&content, "\n  }")
            .into_owned();
    }
    if count(&content, "dateFormatter") == 1 {
        content = remove_line_contains(&content, "dateFormatter");
    }
    if count(&content, "this.refs") >= 1 {
        content = content.replace("this.refs", "this.$refs");
    }
    for name in [
        "getIntDictOptions",
        "getStrDictOptions",
        "getBoolDictOptions",
    ] {
        if count(&content, name) == 1 {
            content = content.replace(&format!("{name}, "), "");
        }
    }
    if count(&content, "DICT_TYPE.") == 0 {
        content = remove_line_contains(&content, "DICT_TYPE");
    }
    if template.contains("vue3_admin_uniapp") {
        content = BLANK_LINE.replace_all(&content, "").into_owned();
        if !content.ends_with('\n') {
            content.push('\n');
        }
    }
    content
}

/// `execute`：返回按顺序排列的（文件路径，代码）。
pub(crate) fn execute(
    settings: &CodegenSettings,
    input: &GenerateInput<'_>,
) -> Result<Vec<(String, String)>, GenerateError> {
    let columns: Vec<Rc<ColumnData>> = input.columns.iter().cloned().map(Rc::new).collect();
    let sub_tables: Vec<Rc<TableData>> = input.sub_tables.iter().cloned().map(Rc::new).collect();
    let sub_columns_list: Vec<Vec<Rc<ColumnData>>> = input
        .sub_columns_list
        .iter()
        .map(|list| list.iter().cloned().map(Rc::new).collect())
        .collect();
    let mut bindings = init_bindings(settings, input, &columns, &sub_tables, &sub_columns_list)?;
    let table = input.table;
    let rust = settings.backend == CodegenBackend::Rust
        && rust_table(&mut bindings, table, &columns, settings, input.source_types);
    let template_type = table.template_type;
    let engine = velocity();
    let mut result: Vec<(String, String)> = Vec::new();
    let mut sources: HashMap<String, String> = HashMap::new();

    let mut generate = |bindings: &Bindings,
                        template: &str,
                        path: &str,
                        sub: Option<(&TableData, usize)>|
     -> Result<(), GenerateError> {
        let file_path = format_file_path(path, settings, bindings, table, sub)?;
        let source = match sub {
            Some((_, index)) => format!("{template}[subIndex={index}]"),
            None => template.to_owned(),
        };
        if let Some(previous) = sources.get(&file_path) {
            return Err(GenerateError::Internal(format!(
                "生成文件路径重复：{file_path}，来源模板：{previous}、{source}"
            )));
        }
        sources.insert(file_path.clone(), source);
        if !engine.contains(template) {
            return Err(GenerateError::Internal(format!("模板不存在：{template}")));
        }
        let content = engine
            .render(template, &bindings.map)
            .map_err(GenerateError::Internal)?;
        result.push((file_path, pretty_code(content, template)));
        Ok(())
    };

    for (template, path) in templates(settings, table.front_type, rust) {
        if template.contains("codegen/vue3_admin_uniapp/")
            && !match_uniapp_template(template_type, &template)
        {
            continue;
        }
        if template.contains("_sub") {
            if sub_tables.is_empty() {
                continue;
            }
            if (template.contains("_normal")
                && template_type != Some(codegen_template_type::MASTER_NORMAL))
                || (template.contains("_erp")
                    && template_type != Some(codegen_template_type::MASTER_ERP))
                || (template.contains("_inner")
                    && template_type != Some(codegen_template_type::MASTER_INNER))
            {
                continue;
            }
            for (index, sub_table) in sub_tables.iter().enumerate() {
                bindings
                    .map
                    .insert("subIndex".into(), Value::Int(index as i64));
                generate(&bindings, &template, &path, Some((sub_table, index)))?;
            }
            bindings.map.remove("subIndex");
            continue;
        } else if template.contains("pageReqVO") {
            if template_type == Some(codegen_template_type::TREE) {
                continue;
            }
        } else if template.contains("listReqVO") {
            if template_type != Some(codegen_template_type::TREE) {
                continue;
            }
        } else if (template.contains("importExcelVO")
            || template.contains("importRespVO")
            || template.contains("views/import.vue"))
            && !settings.import_enable
        {
            continue;
        }
        generate(&bindings, &template, &path, None)?;
    }
    Ok(result)
}

/// 推导 Rust 原生后端的 `$rust`；不在范围内时记下原因、返回假（照旧输出 Java 后端文件）。
fn rust_table(
    bindings: &mut Bindings,
    table: &TableData,
    columns: &[Rc<ColumnData>],
    settings: &CodegenSettings,
    source: &SourceTypes,
) -> bool {
    // 开启导入时 Vue 页与菜单 SQL 带导入按钮，Rust 原生后端没有导入接口
    if settings.import_enable {
        tracing::info!(
            table = table.table_name.as_deref().unwrap_or_default(),
            "开启了导入（importEnable），后端输出 Java 文件"
        );
        return false;
    }
    let text_of = |key: &str| {
        bindings
            .map
            .get(key)
            .map(Value::to_java_string)
            .unwrap_or_default()
    };
    let permission_prefix = text_of("permissionPrefix");
    let strike_case = text_of("simpleClassName_strikeCase");
    let names = Names {
        simple_class_name: &bindings.simple_class_name,
        permission_prefix: &permission_prefix,
        strike_case: &strike_case,
        delete_batch: settings.delete_batch_enable,
    };
    match rust_backend::build(table, columns, bindings.scene.as_deref(), &names, source) {
        Ok(rust) => {
            bindings
                .map
                .insert("rust".into(), Value::Obj(Rc::new(rust)));
            true
        }
        Err(reason) => {
            tracing::info!(
                table = table.table_name.as_deref().unwrap_or_default(),
                reason,
                "表不在 Rust 生成范围，后端输出 Java 文件"
            );
            false
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_templates_parse() {
        let engine = velocity();
        assert_eq!(templates::TEMPLATES.len(), 113);
        for (name, _) in templates::TEMPLATES {
            assert!(engine.contains(name), "{name}");
        }
    }
}
