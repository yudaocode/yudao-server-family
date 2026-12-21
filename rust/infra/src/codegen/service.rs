//! 代码生成的表、字段定义维护与代码生成，对应 Java `CodegenServiceImpl`、`DatabaseTableServiceImpl`。
//!
//! `infra_codegen_table`、`infra_codegen_column` 忽略租户（`@TenantIgnore`），逻辑删除。
//! 更新按 MyBatis-Plus `updateById` 的 NOT_NULL 策略：请求里为 null 的字段不更新。

use std::collections::{HashMap, HashSet};
use std::fmt::Display;

use sea_orm::sea_query::{Expr, SimpleExpr};
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectOptions, ConnectionTrait, Database, DatabaseConnection,
    DbBackend, EntityTrait, QueryFilter, QueryOrder, TransactionTrait,
};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::{mark_deleted, mark_deleted_by, not_deleted};
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::builder::{self, ColumnDefault};
use super::engine::generator::{
    self as engine, CodegenBackend, CodegenSettings, GenerateError, GenerateInput,
};
use super::engine::rust::SourceTypes;
use super::meta::database::{self as meta, DbTable, DbTableInfo};
use super::meta::model::{ColumnData, TableData};
use crate::InfraCtx;
use crate::datasource::{CONNECT_TIMEOUT, ID_MASTER, jdbc_to_driver_url};
use crate::entity::codegen_column::{
    self, ActiveModel as ColumnActiveModel, Column as ColumnCol, Entity as ColumnEntity,
};
use crate::entity::codegen_table::{
    self, ActiveModel as TableActiveModel, Column as TableCol, Entity as TableEntity,
};
use crate::entity::data_source_config;
use crate::enums::error_code::{
    CODEGEN_COLUMN_NOT_EXISTS, CODEGEN_IMPORT_COLUMNS_NULL, CODEGEN_IMPORT_TABLE_NULL,
    CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE, CODEGEN_MASTER_TABLE_NOT_EXISTS,
    CODEGEN_SUB_COLUMN_NOT_EXISTS, CODEGEN_SYNC_NONE_CHANGE, CODEGEN_TABLE_EXISTS,
    CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL, CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL,
    CODEGEN_TABLE_NOT_EXISTS,
};
use crate::enums::{codegen_scene, codegen_template_type};

/// Java 把 null 参数格式化为 `null`。
struct JavaOpt(Option<i64>);

impl Display for JavaOpt {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self.0 {
            Some(value) => write!(f, "{value}"),
            None => f.write_str("null"),
        }
    }
}

// ========== 数据源 ==========

async fn select_data_source_config(
    db: &DatabaseConnection,
    id: i64,
) -> Result<Option<data_source_config::Model>> {
    Ok(data_source_config::Entity::find()
        .filter(not_deleted(data_source_config::Entity))
        .filter(data_source_config::Column::Id.eq(id))
        .one(db)
        .await?)
}

/// 在数据源上执行元数据读取：编号 0 用主库连接；其它读 `infra_data_source_config`，解密密码后临时建立连接，
/// 用完关闭。数据源不存在时与 Java `Assert.notNull` 一样是系统异常。
async fn with_source_db<T>(
    ctx: &InfraCtx,
    id: i64,
    action: impl AsyncFnOnce(&DatabaseConnection) -> Result<T>,
) -> Result<T> {
    if id == ID_MASTER {
        return action(&ctx.db).await;
    }
    let Some(config) = select_data_source_config(&ctx.db, id).await? else {
        return Err(Error::internal(format!("数据源({id}) 不存在！")));
    };
    let password =
        yudao_framework::db::encrypt::decrypt(&config.password, &ctx.datasource.encryptor_password)
            .map_err(Error::internal)?
            .unwrap_or_default();
    let Some(url) = jdbc_to_driver_url(&config.url, &config.username, &password) else {
        return Err(Error::internal(format!(
            "数据源({id}) 不是 MySQL 或 PostgreSQL，暂不支持读取表结构"
        )));
    };
    let mut options = ConnectOptions::new(url);
    options
        .connect_timeout(CONNECT_TIMEOUT)
        .acquire_timeout(CONNECT_TIMEOUT)
        .max_connections(1)
        .sqlx_logging(false);
    let db = Database::connect(options).await?;
    let result = action(&db).await;
    let _ = db.close().await;
    result
}

/// 数据源的数据库类型（mybatis-plus `DbType` 枚举名）。数据源不存在时与 Java 的空指针一样是系统异常。
async fn db_type_of(ctx: &InfraCtx, id: i64) -> Result<&'static str> {
    if id == ID_MASTER {
        if let Some(url) = ctx.datasource.master_url.as_deref() {
            return Ok(meta::db_type_of_url(url));
        }
        return Ok(match ctx.db.get_database_backend() {
            DbBackend::MySql => "MYSQL",
            DbBackend::Postgres => "POSTGRE_SQL",
            DbBackend::Sqlite => "SQLITE",
            _ => "OTHER",
        });
    }
    match select_data_source_config(&ctx.db, id).await? {
        Some(config) => Ok(meta::db_type_of_url(&config.url)),
        None => Err(Error::internal(format!("数据源({id}) 不存在"))),
    }
}

// ========== 查询 ==========

fn tables() -> sea_orm::Select<TableEntity> {
    TableEntity::find().filter(not_deleted(TableEntity))
}

fn columns() -> sea_orm::Select<ColumnEntity> {
    ColumnEntity::find().filter(not_deleted(ColumnEntity))
}

pub(crate) async fn select_table<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<codegen_table::Model>> {
    Ok(tables().filter(TableCol::Id.eq(id)).one(db).await?)
}

/// 按排序读取表的字段，对应 `CodegenColumnMapper.selectListByTableId`。
pub(crate) async fn select_columns<C: ConnectionTrait>(
    db: &C,
    table_id: i64,
) -> Result<Vec<codegen_column::Model>> {
    Ok(columns()
        .filter(ColumnCol::TableId.eq(table_id))
        .order_by_asc(ColumnCol::OrdinalPosition)
        .order_by_asc(ColumnCol::Id)
        .all(db)
        .await?)
}

/// 数据源下已导入的表，对应 `selectListByDataSourceConfigId`。
pub(crate) async fn select_tables_by_data_source(
    db: &DatabaseConnection,
    data_source_config_id: i64,
) -> Result<Vec<codegen_table::Model>> {
    Ok(tables()
        .filter(TableCol::DataSourceConfigId.eq(data_source_config_id))
        .order_by_asc(TableCol::Id)
        .all(db)
        .await?)
}

/// 分页条件，对应 `CodegenTablePageReqVO`。
pub(crate) struct TablePageQuery {
    pub table_name: Option<String>,
    pub table_comment: Option<String>,
    pub class_name: Option<String>,
    pub create_time: [Option<chrono::NaiveDateTime>; 2],
}

pub(crate) async fn select_table_page(
    db: &DatabaseConnection,
    page: PageParam,
    query: TablePageQuery,
) -> Result<PageResult<codegen_table::Model>> {
    let mut select = tables();
    if let Some(value) = query.table_name.filter(|value| !value.is_empty()) {
        select = select.filter(TableCol::TableName.contains(value));
    }
    if let Some(value) = query.table_comment.filter(|value| !value.is_empty()) {
        select = select.filter(TableCol::TableComment.contains(value));
    }
    if let Some(value) = query.class_name.filter(|value| !value.is_empty()) {
        select = select.filter(TableCol::ClassName.contains(value));
    }
    // `betweenIfPresent`：两端都有值时才加条件
    if let [Some(begin), Some(end)] = query.create_time {
        select = select.filter(TableCol::CreateTime.between(begin, end));
    }
    paginate(select.order_by_desc(TableCol::UpdateTime), db, page).await
}

/// 数据库中尚未导入的表，按 `name`、`comment` 子串过滤（区分大小写）。
pub(crate) async fn get_database_table_list(
    ctx: &InfraCtx,
    data_source_config_id: i64,
    name: Option<String>,
    comment: Option<String>,
) -> Result<Vec<DbTable>> {
    let tables = with_source_db(ctx, data_source_config_id, async |db| {
        meta::list_tables(db).await
    })
    .await?;
    let exists: HashSet<String> = select_tables_by_data_source(&ctx.db, data_source_config_id)
        .await?
        .into_iter()
        .map(|table| table.table_name)
        .collect();
    let name = name.filter(|value| !value.is_empty());
    let comment = comment.filter(|value| !value.is_empty());
    Ok(tables
        .into_iter()
        .filter(|table| name.as_deref().is_none_or(|name| table.name.contains(name)))
        .filter(|table| {
            comment
                .as_deref()
                .is_none_or(|comment| table.comment.contains(comment))
        })
        .filter(|table| !exists.contains(&table.name))
        .collect())
}

// ========== 导入 ==========

/// `validateTableInfo`：表存在、表注释非空、有字段、每个字段都有注释。
fn validate_table_info(info: Option<DbTableInfo>) -> Result<DbTableInfo> {
    let Some(info) = info else {
        return Err(Error::service(CODEGEN_IMPORT_TABLE_NULL));
    };
    if info.comment.is_empty() {
        return Err(Error::service(CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL));
    }
    if info.fields.is_empty() {
        return Err(Error::service(CODEGEN_IMPORT_COLUMNS_NULL));
    }
    if let Some(field) = info.fields.iter().find(|field| field.comment.is_empty()) {
        return Err(Error::service_args(
            CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL,
            &[&field.name],
        ));
    }
    Ok(info)
}

fn column_active_model(
    table_id: i64,
    column: ColumnDefault,
    operator: &Option<String>,
    now: chrono::NaiveDateTime,
) -> ColumnActiveModel {
    let mut model = ColumnActiveModel {
        table_id: Set(table_id),
        column_name: Set(column.column_name),
        data_type: Set(column.data_type),
        column_comment: Set(column.column_comment),
        nullable: Set(column.nullable),
        primary_key: Set(column.primary_key),
        ordinal_position: Set(column.ordinal_position),
        java_type: Set(column.java_type),
        java_field: Set(column.java_field),
        create_operation: Set(column.create_operation),
        update_operation: Set(column.update_operation),
        list_operation: Set(column.list_operation),
        list_operation_condition: Set(column.list_operation_condition),
        list_operation_result: Set(column.list_operation_result),
        html_type: Set(column.html_type),
        creator: Set(operator.clone()),
        updater: Set(operator.clone()),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    // insert 跳过 null 字段：dictType 取库默认值 ''，example 为 null 时取库默认值 NULL
    if let Some(example) = column.example {
        model.example = Set(Some(example));
    }
    model
}

async fn insert_columns<C: ConnectionTrait>(
    db: &C,
    table_id: i64,
    columns: Vec<ColumnDefault>,
    operator: &Option<String>,
) -> Result<()> {
    if columns.is_empty() {
        return Ok(());
    }
    let now = yudao_framework::common::util::time::now();
    // 逐条插入：示例值缺省时不写入该列，各行的列集合可能不同
    for column in columns {
        yudao_framework::db::insert(db, column_active_model(table_id, column, operator, now))
            .await?
            .exec(db)
            .await?;
    }
    Ok(())
}

/// `createCodegenList`：整个请求在一个事务里，任一张表失败全部回滚。
pub(crate) async fn create_codegen_list(
    ctx: &InfraCtx,
    settings: &CodegenSettings,
    operator: Option<String>,
    author: String,
    data_source_config_id: i64,
    table_names: Vec<String>,
) -> Result<Vec<i64>> {
    let txn = ctx.db.begin().await?;
    let ids = with_source_db(ctx, data_source_config_id, async |source| {
        let mut ids = Vec::with_capacity(table_names.len());
        for table_name in &table_names {
            let info = validate_table_info(meta::get_table(source, table_name).await?)?;
            let exists = tables()
                .filter(TableCol::TableName.eq(info.name.as_str()))
                .filter(TableCol::DataSourceConfigId.eq(data_source_config_id))
                .one(&txn)
                .await?;
            if exists.is_some() {
                return Err(Error::service(CODEGEN_TABLE_EXISTS));
            }
            let table = builder::build_table(&info);
            let now = yudao_framework::common::util::time::now();
            let model = TableActiveModel {
                data_source_config_id: Set(data_source_config_id),
                scene: Set(codegen_scene::ADMIN),
                table_name: Set(table.table_name),
                table_comment: Set(table.table_comment),
                module_name: Set(table.module_name),
                business_name: Set(table.business_name),
                class_name: Set(table.class_name),
                class_comment: Set(table.class_comment),
                author: Set(author.clone()),
                template_type: Set(table.template_type as i16),
                front_type: Set(i16::try_from(settings.front_type).map_err(Error::internal)?),
                creator: Set(operator.clone()),
                updater: Set(operator.clone()),
                create_time: Set(now),
                update_time: Set(now),
                ..Default::default()
            };
            let table_id = yudao_framework::db::insert(&txn, model)
                .await?
                .exec(&txn)
                .await?
                .last_insert_id;
            let mut columns = builder::build_columns(&info.fields);
            // 没有主键时把第一列作为主键（其它默认值已按非主键计算）
            if !info.have_primary_key
                && let Some(first) = columns.first_mut()
            {
                first.primary_key = true;
            }
            insert_columns(&txn, table_id, columns, &operator).await?;
            ids.push(table_id);
        }
        Ok(ids)
    })
    .await?;
    txn.commit().await?;
    Ok(ids)
}

// ========== 更新 ==========

/// `CodegenTableSaveReqVO` 转换出的待更新字段（null 不更新）。
#[derive(Debug, Default)]
pub(crate) struct TableUpdate {
    pub id: Option<i64>,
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

/// `CodegenColumnSaveReqVO` 转换出的待更新字段（null 不更新）。
#[derive(Debug, Default)]
pub(crate) struct ColumnUpdate {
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

/// 收集非 null 字段的 `SET` 表达式。
struct SetList<C> {
    items: Vec<(C, SimpleExpr)>,
}

impl<C> SetList<C> {
    fn new() -> Self {
        Self { items: Vec::new() }
    }

    fn set<V: Into<sea_orm::Value>>(&mut self, column: C, value: Option<V>) -> &mut Self {
        if let Some(value) = value {
            self.items.push((column, Expr::value(value.into())));
        }
        self
    }
}

/// MyBatis-Plus `updateById`：只更新非 null 字段，自动填充 `updater`、`update_time`，带 `deleted = 0` 条件。
async fn update_by_id<E, C>(
    db: &C,
    id: i64,
    sets: SetList<E::Column>,
    updater: E::Column,
    update_time: E::Column,
    id_column: E::Column,
    operator: &Option<String>,
) -> Result<()>
where
    E: EntityTrait,
    C: ConnectionTrait,
{
    let mut update = E::update_many();
    for (column, value) in sets.items {
        update = update.col_expr(column, value);
    }
    if let Some(operator) = operator {
        update = update.col_expr(updater, Expr::value(operator.clone()));
    }
    update
        .col_expr(
            update_time,
            Expr::value(yudao_framework::common::util::time::now()),
        )
        .filter(id_column.eq(id))
        .filter(not_deleted(E::default()))
        .exec(db)
        .await?;
    Ok(())
}

/// `updateCodegen`：主子表的子表校验主表与关联字段；按 NOT_NULL 策略更新表与各字段（不校验字段归属）。
pub(crate) async fn update_codegen(
    ctx: &InfraCtx,
    operator: Option<String>,
    table: TableUpdate,
    columns: Vec<Option<ColumnUpdate>>,
) -> Result<()> {
    let txn = ctx.db.begin().await?;
    let Some(table_id) = table.id else {
        return Err(Error::service(CODEGEN_TABLE_NOT_EXISTS));
    };
    if select_table(&txn, table_id).await?.is_none() {
        return Err(Error::service(CODEGEN_TABLE_NOT_EXISTS));
    }
    if table.template_type == Some(codegen_template_type::SUB) {
        let master_exists = match table.master_table_id {
            Some(id) => select_table(&txn, id).await?.is_some(),
            None => false,
        };
        if !master_exists {
            return Err(Error::service_args(
                CODEGEN_MASTER_TABLE_NOT_EXISTS,
                &[&JavaOpt(table.master_table_id)],
            ));
        }
        // Java `CollUtil.findOne(columns, column -> column.getId().equals(subJoinColumnId))`：
        // 在命中前遇到 null 成员或没有编号的字段时为空指针
        let mut found = false;
        for column in &columns {
            let Some(id) = column.as_ref().and_then(|column| column.id) else {
                return Err(Error::internal("字段编号为空"));
            };
            if Some(id) == table.sub_join_column_id {
                found = true;
                break;
            }
        }
        if !found {
            return Err(Error::service_args(
                CODEGEN_SUB_COLUMN_NOT_EXISTS,
                &[&JavaOpt(table.sub_join_column_id)],
            ));
        }
    }

    let mut sets = SetList::new();
    sets.set(TableCol::Scene, table.scene)
        .set(TableCol::TableName, table.table_name)
        .set(TableCol::TableComment, table.table_comment)
        .set(TableCol::Remark, table.remark)
        .set(TableCol::ModuleName, table.module_name)
        .set(TableCol::BusinessName, table.business_name)
        .set(TableCol::ClassName, table.class_name)
        .set(TableCol::ClassComment, table.class_comment)
        .set(TableCol::Author, table.author)
        .set(TableCol::TemplateType, table.template_type)
        .set(TableCol::FrontType, table.front_type)
        .set(TableCol::ParentMenuId, table.parent_menu_id)
        .set(TableCol::MasterTableId, table.master_table_id)
        .set(TableCol::SubJoinColumnId, table.sub_join_column_id)
        .set(TableCol::SubJoinMany, table.sub_join_many)
        .set(TableCol::TreeParentColumnId, table.tree_parent_column_id)
        .set(TableCol::TreeNameColumnId, table.tree_name_column_id);
    update_by_id::<TableEntity, _>(
        &txn,
        table_id,
        sets,
        TableCol::Updater,
        TableCol::UpdateTime,
        TableCol::Id,
        &operator,
    )
    .await?;

    // `BeanUtils.toBean(list, ...)` 滤掉 null 成员（请求校验时 `@Valid` 同样跳过它们）
    for column in columns.into_iter().flatten() {
        // `updateById` 的编号为 null 时不更新任何行
        let Some(id) = column.id else { continue };
        let mut sets = SetList::new();
        sets.set(ColumnCol::TableId, column.table_id)
            .set(ColumnCol::ColumnName, column.column_name)
            .set(ColumnCol::DataType, column.data_type)
            .set(ColumnCol::ColumnComment, column.column_comment)
            .set(ColumnCol::Nullable, column.nullable)
            .set(ColumnCol::PrimaryKey, column.primary_key)
            .set(ColumnCol::OrdinalPosition, column.ordinal_position)
            .set(ColumnCol::JavaType, column.java_type)
            .set(ColumnCol::JavaField, column.java_field)
            .set(ColumnCol::DictType, column.dict_type)
            .set(ColumnCol::Example, column.example)
            .set(ColumnCol::CreateOperation, column.create_operation)
            .set(ColumnCol::UpdateOperation, column.update_operation)
            .set(ColumnCol::ListOperation, column.list_operation)
            .set(
                ColumnCol::ListOperationCondition,
                column.list_operation_condition,
            )
            .set(ColumnCol::ListOperationResult, column.list_operation_result)
            .set(ColumnCol::HtmlType, column.html_type);
        update_by_id::<ColumnEntity, _>(
            &txn,
            id,
            sets,
            ColumnCol::Updater,
            ColumnCol::UpdateTime,
            ColumnCol::Id,
            &operator,
        )
        .await?;
    }
    txn.commit().await?;
    Ok(())
}

// ========== 同步 ==========

/// `syncCodegenFromDB`：字段名在库中已不存在、或类型/可空/主键/注释/排序有变化的旧字段删除，
/// 其余库字段（新增与变化的）按导入规则重新生成。旧字段排序从 1 开始而这里按 0 开始比较，
/// 所以未手工调整排序时每次都会全量重建（与 Java 相同）。
pub(crate) async fn sync_codegen_from_db(
    ctx: &InfraCtx,
    operator: Option<String>,
    table_id: i64,
) -> Result<()> {
    let txn = ctx.db.begin().await?;
    let Some(table) = select_table(&txn, table_id).await? else {
        return Err(Error::service(CODEGEN_TABLE_NOT_EXISTS));
    };
    let info = with_source_db(ctx, table.data_source_config_id, async |source| {
        meta::get_table(source, &table.table_name).await
    })
    .await?;
    let info = validate_table_info(info)?;
    let existing = select_columns(&txn, table_id).await?;
    let mut by_name: HashMap<&str, &codegen_column::Model> = HashMap::new();
    for column in &existing {
        by_name.entry(column.column_name.as_str()).or_insert(column);
    }
    let modified: HashSet<&str> = info
        .fields
        .iter()
        .enumerate()
        .filter_map(|(index, field)| {
            let column = by_name.get(field.name.as_str())?;
            let same = field.jdbc_type == column.data_type
                && field.nullable == column.nullable
                && field.key_flag == column.primary_key
                && field.comment == column.column_comment;
            (!same || i64::from(column.ordinal_position) != index as i64)
                .then_some(field.name.as_str())
        })
        .collect();
    let field_names: HashSet<&str> = info
        .fields
        .iter()
        .map(|field| field.name.as_str())
        .collect();
    let delete_ids: Vec<i64> = existing
        .iter()
        .filter(|column| {
            !field_names.contains(column.column_name.as_str())
                || modified.contains(column.column_name.as_str())
        })
        .map(|column| column.id)
        .collect();
    let remaining: Vec<_> = info
        .fields
        .iter()
        .filter(|field| {
            !(by_name.contains_key(field.name.as_str()) && !modified.contains(field.name.as_str()))
        })
        .cloned()
        .collect();
    if remaining.is_empty() && delete_ids.is_empty() {
        return Err(Error::service(CODEGEN_SYNC_NONE_CHANGE));
    }
    insert_columns(
        &txn,
        table_id,
        builder::build_columns(&remaining),
        &operator,
    )
    .await?;
    if !delete_ids.is_empty() {
        // `deleteByIds(ids)` 带更新填充：updater（没有登录用户时为空）与 update_time
        mark_deleted_by(ColumnEntity::update_many(), operator.clone())
            .filter(ColumnCol::Id.is_in(delete_ids))
            .exec(&txn)
            .await?;
    }
    txn.commit().await?;
    Ok(())
}

// ========== 删除 ==========

pub(crate) async fn delete_codegen(
    ctx: &InfraCtx,
    operator: Option<String>,
    table_id: i64,
) -> Result<()> {
    let txn = ctx.db.begin().await?;
    if select_table(&txn, table_id).await?.is_none() {
        return Err(Error::service(CODEGEN_TABLE_NOT_EXISTS));
    }
    delete_tables(&txn, operator, &[table_id]).await?;
    txn.commit().await?;
    Ok(())
}

/// `deleteCodegenList`：不校验存在，逻辑删除表定义及其字段；空列表不做任何事。
pub(crate) async fn delete_codegen_list(
    ctx: &InfraCtx,
    operator: Option<String>,
    table_ids: &[i64],
) -> Result<()> {
    if table_ids.is_empty() {
        return Ok(());
    }
    let txn = ctx.db.begin().await?;
    delete_tables(&txn, operator, table_ids).await?;
    txn.commit().await?;
    Ok(())
}

/// 表按主键删除（`deleteById`/`deleteByIds`，带更新填充）；字段按 `table_id` 条件删除（`deleteListByTableId`，
/// wrapper 删除不填充 updater 与 update_time）。
async fn delete_tables<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    table_ids: &[i64],
) -> Result<()> {
    mark_deleted_by(TableEntity::update_many(), operator)
        .filter(TableCol::Id.is_in(table_ids.iter().copied()))
        .exec(db)
        .await?;
    mark_deleted(ColumnEntity::update_many())
        .filter(ColumnCol::TableId.is_in(table_ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

// ========== 生成 ==========

pub(crate) fn table_data(model: &codegen_table::Model) -> TableData {
    TableData {
        id: Some(model.id),
        data_source_config_id: Some(model.data_source_config_id),
        scene: Some(i32::from(model.scene)),
        table_name: Some(model.table_name.clone()),
        table_comment: Some(model.table_comment.clone()),
        remark: model.remark.clone(),
        module_name: Some(model.module_name.clone()),
        business_name: Some(model.business_name.clone()),
        class_name: Some(model.class_name.clone()),
        class_comment: Some(model.class_comment.clone()),
        author: Some(model.author.clone()),
        template_type: Some(i32::from(model.template_type)),
        front_type: Some(i32::from(model.front_type)),
        parent_menu_id: model.parent_menu_id,
        master_table_id: model.master_table_id,
        sub_join_column_id: model.sub_join_column_id,
        sub_join_many: model.sub_join_many,
        tree_parent_column_id: model.tree_parent_column_id,
        tree_name_column_id: model.tree_name_column_id,
    }
}

pub(crate) fn column_data(model: &codegen_column::Model) -> ColumnData {
    ColumnData {
        id: Some(model.id),
        table_id: Some(model.table_id),
        column_name: Some(model.column_name.clone()),
        data_type: Some(model.data_type.clone()),
        column_comment: Some(model.column_comment.clone()),
        nullable: Some(model.nullable),
        primary_key: Some(model.primary_key),
        ordinal_position: Some(model.ordinal_position),
        java_type: Some(model.java_type.clone()),
        java_field: Some(model.java_field.clone()),
        dict_type: model.dict_type.clone(),
        example: model.example.clone(),
        create_operation: Some(model.create_operation),
        update_operation: Some(model.update_operation),
        list_operation: Some(model.list_operation),
        list_operation_condition: Some(model.list_operation_condition.clone()),
        list_operation_result: Some(model.list_operation_result),
        html_type: Some(model.html_type.clone()),
    }
}

/// 是否要读实际列类型：与 Rust 原生后端的入口条件一致（`rust_table`、`rust::build`），开启导入、非管理后台场景、
/// 非单表时一定回退 Java 输出，用不到列类型，不查 PostgreSQL 元数据。
fn reads_source_types(
    settings: &CodegenSettings,
    db_type: &str,
    scene: i16,
    template_type: i16,
) -> bool {
    settings.backend == CodegenBackend::Rust
        && !settings.import_enable
        && db_type == "POSTGRE_SQL"
        && scene == codegen_scene::ADMIN
        && i32::from(template_type) == codegen_template_type::ONE
}

/// Rust 原生后端要确认的实际列类型：只在 Rust 后端、管理后台单表、PostgreSQL 数据源且未开启导入时读取（导入时存的
/// JDBC 类型把枚举、`timestamptz` 等归一，见 [`SourceTypes`]）；读取失败时记警告，这张表输出 Java 后端。
async fn source_types(
    ctx: &InfraCtx,
    settings: &CodegenSettings,
    db_type: &str,
    table: &codegen_table::Model,
) -> SourceTypes {
    if !reads_source_types(settings, db_type, table.scene, table.template_type) {
        return SourceTypes::Unchecked;
    }
    let name = table.table_name.clone();
    match with_source_db(ctx, table.data_source_config_id, async |db| {
        meta::postgres_column_types(db, &name).await
    })
    .await
    {
        Ok(types) => SourceTypes::Postgres(types),
        Err(error) => {
            tracing::warn!(table = %name, %error, "读不到表的实际列类型，代码生成输出 Java 后端");
            SourceTypes::Unavailable(error.to_string())
        }
    }
}

/// `generationCodes`：返回按输出顺序排列的（文件路径，代码）。
pub(crate) async fn generation_codes(
    ctx: &InfraCtx,
    settings: &CodegenSettings,
    table_id: i64,
) -> Result<Vec<(String, String)>> {
    let Some(table) = select_table(&ctx.db, table_id).await? else {
        return Err(Error::service(CODEGEN_TABLE_NOT_EXISTS));
    };
    let columns = select_columns(&ctx.db, table_id).await?;
    if columns.is_empty() {
        return Err(Error::service(CODEGEN_COLUMN_NOT_EXISTS));
    }
    let mut sub_tables = Vec::new();
    let mut sub_columns_list = Vec::new();
    if codegen_template_type::MASTERS.contains(&table.template_type) {
        // Java 的查询没有 ORDER BY，这里按编号排序
        let subs = tables()
            .filter(TableCol::TemplateType.eq(codegen_template_type::SUB))
            .filter(TableCol::MasterTableId.eq(table_id))
            .order_by_asc(TableCol::Id)
            .all(&ctx.db)
            .await?;
        if subs.is_empty() {
            return Err(Error::service(CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE));
        }
        for sub in &subs {
            let sub_columns = select_columns(&ctx.db, sub.id).await?;
            if !sub_columns
                .iter()
                .any(|column| Some(column.id) == sub.sub_join_column_id)
            {
                return Err(Error::service_args(
                    CODEGEN_SUB_COLUMN_NOT_EXISTS,
                    &[&sub.id],
                ));
            }
            sub_tables.push(table_data(sub));
            sub_columns_list.push(sub_columns.iter().map(column_data).collect::<Vec<_>>());
        }
    }
    let db_type = db_type_of(ctx, table.data_source_config_id).await?;
    let source_types = source_types(ctx, settings, db_type, &table).await;
    let table = table_data(&table);
    let columns: Vec<ColumnData> = columns.iter().map(column_data).collect();
    let settings = settings.clone();
    // 模板渲染是纯计算，放到阻塞线程池
    let result = tokio::task::spawn_blocking(move || {
        engine::execute(
            &settings,
            &GenerateInput {
                db_type,
                table: &table,
                columns: &columns,
                sub_tables: &sub_tables,
                sub_columns_list: &sub_columns_list,
                source_types: &source_types,
            },
        )
    })
    .await
    .map_err(Error::internal)?;
    result.map_err(|error| match error {
        GenerateError::Service(code, arg) => Error::service_args(code, &[&arg]),
        GenerateError::Internal(message) => Error::internal(message),
    })
}

/// 打包成 zip：条目名即文件路径（UTF-8），不写目录条目，DEFLATE 压缩。
pub(crate) fn zip_codes(codes: &[(String, String)]) -> Result<Vec<u8>> {
    use std::io::Write;
    use zip::write::SimpleFileOptions;

    let mut writer = zip::ZipWriter::new(std::io::Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);
    for (path, code) in codes {
        writer
            .start_file(path.as_str(), options)
            .map_err(Error::internal)?;
        writer.write_all(code.as_bytes()).map_err(Error::internal)?;
    }
    Ok(writer.finish().map_err(Error::internal)?.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zip_keeps_order_and_utf8_names() {
        let codes = vec![
            (
                "b/ErrorCodeConstants_手动操作.java".to_owned(),
                "x".repeat(100),
            ),
            ("a/index.vue".to_owned(), "内容".to_owned()),
        ];
        let bytes = zip_codes(&codes).unwrap();
        let mut archive = zip::ZipArchive::new(std::io::Cursor::new(bytes)).unwrap();
        assert_eq!(archive.len(), 2);
        let names: Vec<String> = (0..2)
            .map(|index| {
                archive
                    .by_index(index)
                    .unwrap()
                    .name()
                    .unwrap()
                    .into_owned()
            })
            .collect();
        assert_eq!(names, ["b/ErrorCodeConstants_手动操作.java", "a/index.vue"]);
        let mut entry = archive.by_index(1).unwrap();
        assert_eq!(entry.compression(), zip::CompressionMethod::Deflated);
        let mut text = String::new();
        std::io::Read::read_to_string(&mut entry, &mut text).unwrap();
        assert_eq!(text, "内容");
    }

    #[test]
    fn source_types_only_when_rust_backend_can_use_them() {
        let settings = CodegenSettings::default();
        assert!(reads_source_types(&settings, "POSTGRE_SQL", 1, 1));
        // 回退 Java 输出的情形不查元数据
        assert!(!reads_source_types(&settings, "MYSQL", 1, 1));
        assert!(!reads_source_types(&settings, "POSTGRE_SQL", 2, 1));
        assert!(!reads_source_types(&settings, "POSTGRE_SQL", 1, 2));
        assert!(!reads_source_types(&settings, "POSTGRE_SQL", 1, 10));
        let import = CodegenSettings {
            import_enable: true,
            ..CodegenSettings::default()
        };
        assert!(!reads_source_types(&import, "POSTGRE_SQL", 1, 1));
        let java = CodegenSettings {
            backend: CodegenBackend::Java,
            ..CodegenSettings::default()
        };
        assert!(!reads_source_types(&java, "POSTGRE_SQL", 1, 1));
    }

    #[test]
    fn java_null_formatting() {
        assert_eq!(JavaOpt(None).to_string(), "null");
        assert_eq!(JavaOpt(Some(3)).to_string(), "3");
    }
}
