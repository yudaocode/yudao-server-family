//! 代码生成接口，对应 Java `CodegenController`（`/admin-api/infra/codegen/*`）。

use std::sync::LazyLock;
use yudao_framework::security::Authorize;

use axum::Router;
use axum::body::Body;
use axum::extract::State;
use axum::http::{HeaderValue, header};
use axum::response::Response;
use axum::routing::{delete, get, post, put};
use regex::Regex;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, pattern};
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::meta::database::DbTable;
use super::service::{self, ColumnUpdate, TablePageQuery, TableUpdate};
use crate::InfraCtx;
use crate::entity::{codegen_column, codegen_table};

// ========== DTO ==========

#[derive(Debug, Serialize, ToSchema)]
struct DatabaseTableRespVo {
    name: String,
    comment: String,
}

impl From<DbTable> for DatabaseTableRespVo {
    fn from(table: DbTable) -> Self {
        Self {
            name: table.name,
            comment: table.comment,
        }
    }
}

/// Java `CodegenTableRespVO`；`dataSourceConfigId` 在 VO 里是 `Integer`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct CodegenTableRespVo {
    id: JsonLong,
    scene: i32,
    table_name: String,
    table_comment: String,
    remark: Option<String>,
    module_name: String,
    business_name: String,
    class_name: String,
    class_comment: String,
    author: String,
    template_type: i32,
    front_type: i32,
    parent_menu_id: Option<JsonLong>,
    master_table_id: Option<JsonLong>,
    sub_join_column_id: Option<JsonLong>,
    sub_join_many: Option<bool>,
    tree_parent_column_id: Option<JsonLong>,
    tree_name_column_id: Option<JsonLong>,
    data_source_config_id: i64,
    create_time: JsonDateTime,
    update_time: JsonDateTime,
}

impl From<codegen_table::Model> for CodegenTableRespVo {
    fn from(m: codegen_table::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            scene: m.scene.into(),
            table_name: m.table_name,
            table_comment: m.table_comment,
            remark: m.remark,
            module_name: m.module_name,
            business_name: m.business_name,
            class_name: m.class_name,
            class_comment: m.class_comment,
            author: m.author,
            template_type: m.template_type.into(),
            front_type: m.front_type.into(),
            parent_menu_id: m.parent_menu_id.map(JsonLong),
            master_table_id: m.master_table_id.map(JsonLong),
            sub_join_column_id: m.sub_join_column_id.map(JsonLong),
            sub_join_many: m.sub_join_many,
            tree_parent_column_id: m.tree_parent_column_id.map(JsonLong),
            tree_name_column_id: m.tree_name_column_id.map(JsonLong),
            data_source_config_id: m.data_source_config_id,
            create_time: JsonDateTime(m.create_time),
            update_time: JsonDateTime(m.update_time),
        }
    }
}

#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct CodegenColumnRespVo {
    id: JsonLong,
    table_id: JsonLong,
    column_name: String,
    data_type: String,
    column_comment: String,
    nullable: bool,
    primary_key: bool,
    ordinal_position: i32,
    java_type: String,
    java_field: String,
    dict_type: Option<String>,
    example: Option<String>,
    create_operation: bool,
    update_operation: bool,
    list_operation: bool,
    list_operation_condition: String,
    list_operation_result: bool,
    html_type: String,
    create_time: JsonDateTime,
}

impl From<codegen_column::Model> for CodegenColumnRespVo {
    fn from(m: codegen_column::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            table_id: JsonLong(m.table_id),
            column_name: m.column_name,
            data_type: m.data_type,
            column_comment: m.column_comment,
            nullable: m.nullable,
            primary_key: m.primary_key,
            ordinal_position: m.ordinal_position,
            java_type: m.java_type,
            java_field: m.java_field,
            dict_type: m.dict_type,
            example: m.example,
            create_operation: m.create_operation,
            update_operation: m.update_operation,
            list_operation: m.list_operation,
            list_operation_condition: m.list_operation_condition,
            list_operation_result: m.list_operation_result,
            html_type: m.html_type,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

#[derive(Debug, Serialize, ToSchema)]
struct CodegenDetailRespVo {
    table: Option<CodegenTableRespVo>,
    columns: Vec<CodegenColumnRespVo>,
}

#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct CodegenPreviewRespVo {
    file_path: String,
    code: String,
}

#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct CodegenCreateListReqVo {
    #[schema(required = true)]
    data_source_config_id: Option<i64>,
    #[schema(required = true)]
    table_names: Option<Vec<Option<String>>>,
}

impl Validate for CodegenCreateListReqVo {
    fn validate(&self) -> std::result::Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check(
            "dataSourceConfigId",
            self.data_source_config_id.is_some(),
            "数据源配置的编号不能为空",
        )
        .check("tableNames", self.table_names.is_some(), "表名数组不能为空");
        v.finish()
    }
}

/// Java `CodegenTableSaveReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct CodegenTableSaveReqVo {
    id: Option<i64>,
    #[schema(required = true)]
    scene: Option<i32>,
    #[schema(required = true)]
    table_name: Option<String>,
    #[schema(required = true)]
    table_comment: Option<String>,
    remark: Option<String>,
    #[schema(required = true)]
    module_name: Option<String>,
    #[schema(required = true)]
    business_name: Option<String>,
    #[schema(required = true)]
    class_name: Option<String>,
    #[schema(required = true)]
    class_comment: Option<String>,
    #[schema(required = true)]
    author: Option<String>,
    #[schema(required = true)]
    template_type: Option<i32>,
    #[schema(required = true)]
    front_type: Option<i32>,
    parent_menu_id: Option<i64>,
    master_table_id: Option<i64>,
    sub_join_column_id: Option<i64>,
    sub_join_many: Option<bool>,
    tree_parent_column_id: Option<i64>,
    tree_name_column_id: Option<i64>,
}

/// Java `CodegenColumnSaveReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct CodegenColumnSaveReqVo {
    id: Option<i64>,
    #[schema(required = true)]
    table_id: Option<i64>,
    #[schema(required = true)]
    column_name: Option<String>,
    #[schema(required = true)]
    data_type: Option<String>,
    #[schema(required = true)]
    column_comment: Option<String>,
    #[schema(required = true)]
    nullable: Option<bool>,
    #[schema(required = true)]
    primary_key: Option<bool>,
    #[schema(required = true)]
    ordinal_position: Option<i32>,
    #[schema(required = true)]
    java_type: Option<String>,
    #[schema(required = true)]
    java_field: Option<String>,
    dict_type: Option<String>,
    example: Option<String>,
    #[schema(required = true)]
    create_operation: Option<bool>,
    #[schema(required = true)]
    update_operation: Option<bool>,
    #[schema(required = true)]
    list_operation: Option<bool>,
    #[schema(required = true)]
    list_operation_condition: Option<String>,
    #[schema(required = true)]
    list_operation_result: Option<bool>,
    #[schema(required = true)]
    html_type: Option<String>,
}

#[derive(Debug, Deserialize, ToSchema)]
struct CodegenUpdateReqVo {
    #[schema(required = true)]
    table: Option<CodegenTableSaveReqVo>,
    /// null 成员：`@Valid` 跳过，service 过了表存在性校验后滤掉
    #[schema(required = true)]
    columns: Option<Vec<Option<CodegenColumnSaveReqVo>>>,
}

static LOWER_NAME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^[a-z][a-z0-9]*$").expect("合法的正则"));
static CLASS_NAME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^[A-Z][A-Za-z0-9]*$").expect("合法的正则"));

impl CodegenTableSaveReqVo {
    fn check(&self, v: &mut Violations) {
        v.check("table.scene", self.scene.is_some(), "导入类型不能为空")
            .check(
                "table.tableName",
                self.table_name.is_some(),
                "表名称不能为空",
            )
            .check(
                "table.tableComment",
                self.table_comment.is_some(),
                "表描述不能为空",
            )
            .check(
                "table.moduleName",
                self.module_name.is_some(),
                "模块名不能为空",
            )
            .check(
                "table.moduleName",
                pattern(self.module_name.as_deref(), &LOWER_NAME),
                "模块名只能由小写字母和数字组成，且不能以数字开头",
            )
            .check(
                "table.businessName",
                self.business_name.is_some(),
                "业务名不能为空",
            )
            .check(
                "table.businessName",
                pattern(self.business_name.as_deref(), &LOWER_NAME),
                "业务名只能由小写字母和数字组成，且不能以数字开头",
            )
            .check(
                "table.className",
                self.class_name.is_some(),
                "类名称不能为空",
            )
            .check(
                "table.className",
                pattern(self.class_name.as_deref(), &CLASS_NAME),
                "类名称必须以大写字母开头，且只能由字母和数字组成",
            )
            .check(
                "table.classComment",
                self.class_comment.is_some(),
                "类描述不能为空",
            )
            .check("table.author", self.author.is_some(), "作者不能为空")
            .check(
                "table.templateType",
                self.template_type.is_some(),
                "模板类型不能为空",
            )
            .check(
                "table.frontType",
                self.front_type.is_some(),
                "前端类型不能为空",
            )
            // `isParentMenuIdValid`；`isSubValid`、`isTreeValid` 在 Java 里比较 Integer 与枚举对象，恒为真，不校验
            .check(
                "table.parentMenuIdValid",
                self.scene != Some(1) || self.parent_menu_id.is_some(),
                "上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段",
            );
    }
}

impl CodegenColumnSaveReqVo {
    fn check(&self, v: &mut Violations) {
        v.check("columns.tableId", self.table_id.is_some(), "表编号不能为空")
            .check(
                "columns.columnName",
                self.column_name.is_some(),
                "字段名不能为空",
            )
            .check(
                "columns.dataType",
                self.data_type.is_some(),
                "字段类型不能为空",
            )
            .check(
                "columns.columnComment",
                self.column_comment.is_some(),
                "字段描述不能为空",
            )
            .check(
                "columns.nullable",
                self.nullable.is_some(),
                "是否允许为空不能为空",
            )
            .check(
                "columns.primaryKey",
                self.primary_key.is_some(),
                "是否主键不能为空",
            )
            .check(
                "columns.ordinalPosition",
                self.ordinal_position.is_some(),
                "排序不能为空",
            )
            .check(
                "columns.javaType",
                self.java_type.is_some(),
                "Java 属性类型不能为空",
            )
            .check(
                "columns.javaField",
                self.java_field.is_some(),
                "Java 属性名不能为空",
            )
            .check(
                "columns.createOperation",
                self.create_operation.is_some(),
                "是否为 Create 创建操作的字段不能为空",
            )
            .check(
                "columns.updateOperation",
                self.update_operation.is_some(),
                "是否为 Update 更新操作的字段不能为空",
            )
            .check(
                "columns.listOperation",
                self.list_operation.is_some(),
                "是否为 List 查询操作的字段不能为空",
            )
            .check(
                "columns.listOperationCondition",
                self.list_operation_condition.is_some(),
                "List 查询操作的条件类型不能为空",
            )
            .check(
                "columns.listOperationResult",
                self.list_operation_result.is_some(),
                "是否为 List 查询操作的返回字段不能为空",
            )
            .check(
                "columns.htmlType",
                self.html_type.is_some(),
                "显示类型不能为空",
            );
    }
}

impl Validate for CodegenUpdateReqVo {
    fn validate(&self) -> std::result::Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("table", self.table.is_some(), "表定义不能为空")
            .check("columns", self.columns.is_some(), "字段定义不能为空");
        if let Some(table) = &self.table {
            table.check(&mut v);
        }
        for column in self.columns.iter().flatten().flatten() {
            column.check(&mut v);
        }
        v.finish()
    }
}

impl From<CodegenTableSaveReqVo> for TableUpdate {
    fn from(t: CodegenTableSaveReqVo) -> Self {
        Self {
            id: t.id,
            scene: t.scene,
            table_name: t.table_name,
            table_comment: t.table_comment,
            remark: t.remark,
            module_name: t.module_name,
            business_name: t.business_name,
            class_name: t.class_name,
            class_comment: t.class_comment,
            author: t.author,
            template_type: t.template_type,
            front_type: t.front_type,
            parent_menu_id: t.parent_menu_id,
            master_table_id: t.master_table_id,
            sub_join_column_id: t.sub_join_column_id,
            sub_join_many: t.sub_join_many,
            tree_parent_column_id: t.tree_parent_column_id,
            tree_name_column_id: t.tree_name_column_id,
        }
    }
}

impl From<CodegenColumnSaveReqVo> for ColumnUpdate {
    fn from(c: CodegenColumnSaveReqVo) -> Self {
        Self {
            id: c.id,
            table_id: c.table_id,
            column_name: c.column_name,
            data_type: c.data_type,
            column_comment: c.column_comment,
            nullable: c.nullable,
            primary_key: c.primary_key,
            ordinal_position: c.ordinal_position,
            java_type: c.java_type,
            java_field: c.java_field,
            dict_type: c.dict_type,
            example: c.example,
            create_operation: c.create_operation,
            update_operation: c.update_operation,
            list_operation: c.list_operation,
            list_operation_condition: c.list_operation_condition,
            list_operation_result: c.list_operation_result,
            html_type: c.html_type,
        }
    }
}

// ========== Handler ==========

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/infra/codegen/db/table/list", get(get_database_table_list))
            .route("/infra/codegen/table/list", get(get_codegen_table_list))
            .route("/infra/codegen/table/page", get(get_codegen_table_page))
            .route("/infra/codegen/detail", get(get_codegen_detail))
            .route(
                "/infra/codegen/create-list",
                post(permission(create_codegen_list, "infra:codegen:create")),
            )
            .route(
                "/infra/codegen/update",
                put(permission(update_codegen, "infra:codegen:update")),
            )
            .route("/infra/codegen/sync-from-db", put(sync_codegen_from_db))
            .route("/infra/codegen/delete", delete(delete_codegen))
            .route("/infra/codegen/delete-list", delete(delete_codegen_list))
            .route("/infra/codegen/preview", get(preview_codegen))
            .route("/infra/codegen/download", get(download_codegen)),
    )
}

#[utoipa::path(get, path = "/admin-api/infra/codegen/db/table/list", tag = "管理后台 - 代码生成器", summary = "获得数据库自带的表定义列表", params(("dataSourceConfigId" = i64, Query), ("name" = Option<String>, Query), ("comment" = Option<String>, Query)), responses((status = 200, body = CommonResult<Vec<DatabaseTableRespVo>>)))]
async fn get_database_table_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<Vec<DatabaseTableRespVo>>> {
    let data_source_config_id = params.required_long("dataSourceConfigId")?;
    let name = params.optional("name");
    let comment = params.optional("comment");
    auth.has_permission("infra:codegen:query").await?;
    let tables =
        service::get_database_table_list(&ctx, data_source_config_id, name, comment).await?;
    Ok(CommonResult::success(Some(
        tables.into_iter().map(Into::into).collect(),
    )))
}

#[utoipa::path(get, path = "/admin-api/infra/codegen/table/list", tag = "管理后台 - 代码生成器", summary = "获得表定义列表", params(("dataSourceConfigId" = i64, Query)), responses((status = 200, body = CommonResult<Vec<CodegenTableRespVo>>)))]
async fn get_codegen_table_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<Vec<CodegenTableRespVo>>> {
    let data_source_config_id = params.required_long("dataSourceConfigId")?;
    auth.has_permission("infra:codegen:query").await?;
    let list = service::select_tables_by_data_source(&ctx.db, data_source_config_id).await?;
    Ok(CommonResult::success(Some(
        list.into_iter().map(Into::into).collect(),
    )))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/codegen/table/page",
    tag = "管理后台 - 代码生成器",
    summary = "获得表定义分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("tableName" = Option<String>, Query),
        ("tableComment" = Option<String>, Query),
        ("className" = Option<String>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<CodegenTableRespVo>>))
)]
async fn get_codegen_table_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<CodegenTableRespVo>>> {
    let page = params.page_param()?;
    let query = TablePageQuery {
        table_name: params.prop_string("tableName"),
        table_comment: params.prop_string("tableComment"),
        class_name: params.prop_string("className"),
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("infra:codegen:query").await?;
    let result = service::select_table_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 表不存在时返回 `{table: null, columns: []}`，不报错。
#[utoipa::path(get, path = "/admin-api/infra/codegen/detail", tag = "管理后台 - 代码生成器", summary = "获得表和字段的明细", params(("tableId" = i64, Query)), responses((status = 200, body = CommonResult<CodegenDetailRespVo>)))]
async fn get_codegen_detail(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<CodegenDetailRespVo>> {
    let table_id = params.required_long("tableId")?;
    auth.has_permission("infra:codegen:query").await?;
    let table = service::select_table(&ctx.db, table_id).await?;
    let columns = service::select_columns(&ctx.db, table_id).await?;
    Ok(CommonResult::success(Some(CodegenDetailRespVo {
        table: table.map(Into::into),
        columns: columns.into_iter().map(Into::into).collect(),
    })))
}

/// 作者取登录用户昵称（Java `getLoginUserNickname`）。
#[utoipa::path(post, path = "/admin-api/infra/codegen/create-list", tag = "管理后台 - 代码生成器", summary = "基于数据库的表结构，创建代码生成器的表和字段定义", request_body = CodegenCreateListReqVo, responses((status = 200, body = CommonResult<Vec<i64>>)))]
async fn create_codegen_list(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<CodegenCreateListReqVo>,
) -> Result<CommonResult<Vec<JsonLong>>> {
    let author = caller
        .user
        .info
        .iter()
        .find(|(key, _)| key == "nickname")
        .map(|(_, value)| value.clone())
        // Java 作者为 null 时插入违反非空约束，落入系统异常
        .ok_or_else(|| Error::internal("登录用户没有昵称"))?;
    let ids = service::create_codegen_list(
        &ctx,
        &ctx.codegen,
        caller.operator(),
        author,
        req.data_source_config_id.unwrap_or_default(),
        req.table_names.unwrap_or_default(),
    )
    .await?;
    Ok(CommonResult::success(Some(
        ids.into_iter().map(JsonLong).collect(),
    )))
}

#[utoipa::path(put, path = "/admin-api/infra/codegen/update", tag = "管理后台 - 代码生成器", summary = "更新数据库的表和字段定义", request_body = CodegenUpdateReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_codegen(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<CodegenUpdateReqVo>,
) -> Result<CommonResult<bool>> {
    let table = req.table.map(Into::into).unwrap_or_default();
    let columns = req
        .columns
        .unwrap_or_default()
        .into_iter()
        .map(|column| column.map(Into::into))
        .collect();
    service::update_codegen(&ctx, caller.operator(), table, columns).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(put, path = "/admin-api/infra/codegen/sync-from-db", tag = "管理后台 - 代码生成器", summary = "基于数据库的表结构，同步数据库的表和字段定义", params(("tableId" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn sync_codegen_from_db(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let table_id = params.required_long("tableId")?;
    auth.has_permission("infra:codegen:update").await?;
    service::sync_codegen_from_db(&ctx, caller.operator(), table_id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/codegen/delete", tag = "管理后台 - 代码生成器", summary = "删除数据库的表和字段定义", params(("tableId" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_codegen(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let table_id = params.required_long("tableId")?;
    auth.has_permission("infra:codegen:delete").await?;
    service::delete_codegen(&ctx, auth.operator(), table_id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/codegen/delete-list", tag = "管理后台 - 代码生成器", summary = "批量删除数据库的表和字段定义", params(("tableIds" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_codegen_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let table_ids = params.required_long_list("tableIds")?;
    auth.has_permission("infra:codegen:delete").await?;
    // Java deleteListByTableId 用 `in(table_id, ids)`：空集合拼出 `IN ()` 报系统异常（权限判定之后）
    let table_ids = yudao_framework::db::select_ids(&table_ids)?;
    service::delete_codegen_list(&ctx, auth.operator(), &table_ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/infra/codegen/preview", tag = "管理后台 - 代码生成器", summary = "预览生成代码", params(("tableId" = i64, Query)), responses((status = 200, body = CommonResult<Vec<CodegenPreviewRespVo>>)))]
async fn preview_codegen(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<Vec<CodegenPreviewRespVo>>> {
    let table_id = params.required_long("tableId")?;
    auth.has_permission("infra:codegen:preview").await?;
    let codes = service::generation_codes(&ctx, &ctx.codegen, table_id).await?;
    Ok(CommonResult::success(Some(
        codes
            .into_iter()
            .map(|(file_path, code)| CodegenPreviewRespVo { file_path, code })
            .collect(),
    )))
}

/// zip 二进制；出错时返回 JSON 错误。
#[utoipa::path(get, path = "/admin-api/infra/codegen/download", tag = "管理后台 - 代码生成器", summary = "下载生成代码", params(("tableId" = i64, Query)))]
async fn download_codegen(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<Response> {
    let table_id = params.required_long("tableId")?;
    auth.has_permission("infra:codegen:download").await?;
    let codes = service::generation_codes(&ctx, &ctx.codegen, table_id).await?;
    let bytes = service::zip_codes(&codes)?;
    let mut response = Response::new(Body::from(bytes));
    let headers = response.headers_mut();
    headers.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/zip;charset=UTF-8"),
    );
    headers.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    headers.insert(
        header::CONTENT_DISPOSITION,
        HeaderValue::from_static(
            "attachment;filename=\"codegen.zip\";filename*=UTF-8''codegen.zip",
        ),
    );
    Ok(response)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn first_message(errors: ValidationErrors) -> Vec<String> {
        let mut messages: Vec<String> = errors
            .field_errors()
            .values()
            .flat_map(|list| list.iter())
            .filter_map(|error| error.message.as_ref().map(ToString::to_string))
            .collect();
        messages.sort();
        messages
    }

    #[test]
    fn update_validation() {
        let req: CodegenUpdateReqVo = serde_json::from_value(serde_json::json!({
            "table": {
                "id": 1, "scene": 1, "tableName": "t", "tableComment": "c", "moduleName": "Sys",
                "businessName": "dept", "className": "dept", "classComment": "c", "author": "a",
                "templateType": 1, "frontType": 20, "isParentMenuIdValid": true, "genPath": "x"
            },
            "columns": [{ "id": 1 }]
        }))
        .unwrap();
        let messages = first_message(req.validate().unwrap_err());
        assert!(messages.contains(&"模块名只能由小写字母和数字组成，且不能以数字开头".to_owned()));
        assert!(messages.contains(&"类名称必须以大写字母开头，且只能由字母和数字组成".to_owned()));
        assert!(messages.iter().any(|m| m.starts_with("上级菜单不能为空")));
        assert!(messages.contains(&"显示类型不能为空".to_owned()));
        let req: CodegenUpdateReqVo = serde_json::from_value(serde_json::json!({})).unwrap();
        let messages = first_message(req.validate().unwrap_err());
        assert_eq!(messages, ["字段定义不能为空", "表定义不能为空"]);
    }
}
