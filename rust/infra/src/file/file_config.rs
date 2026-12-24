//! 文件配置，对应 Java `FileConfigServiceImpl`、`FileConfigMapper`。`infra_file_config` 忽略租户。
//!
//! 建过的客户端留在进程内（[`FileClients`]，同 Java `FileClientFactoryImpl`），配置删除后仍可用；每次使用前按
//! 库里的配置更新，改动立即生效（Java 另有 Guava 缓存，10 秒异步刷新）。

use sea_orm::DatabaseConnection;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
    TransactionTrait,
};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::web::{paginate, validate};
use yudao_framework::{Error, Result};

use super::client::{ClientConfig, FileClient, FileClients, Storage};
use super::dto::{FileConfigPageQuery, FileConfigSaveReqVo};
use crate::entity::file_config::{ActiveModel, Column, Entity, Model};
use crate::enums::error_code::{FILE_CONFIG_DELETE_FAIL_MASTER, FILE_CONFIG_NOT_EXISTS};

fn alive() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

pub(super) async fn select_by_id<C: ConnectionTrait>(db: &C, id: i64) -> Result<Option<Model>> {
    let model = alive().filter(Column::Id.eq(id)).one(db).await?;
    if let Some(model) = &model {
        check_model(model)?;
    }
    Ok(model)
}

async fn validate_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<Model> {
    match id {
        Some(id) => select_by_id(db, id)
            .await?
            .ok_or_else(|| Error::service(FILE_CONFIG_NOT_EXISTS)),
        None => Err(Error::service(FILE_CONFIG_NOT_EXISTS)),
    }
}

/// `parseClientConfig`：未知存储器时 Java 空指针（500）；配置校验失败为 400。
fn parse_client_config(
    storage: i32,
    config: &serde_json::Map<String, serde_json::Value>,
) -> Result<ClientConfig> {
    let storage =
        Storage::of(storage).ok_or_else(|| Error::internal(format!("未知的存储器({storage})")))?;
    let config = ClientConfig::from_map(storage, config)?;
    validate(&config)?;
    Ok(config)
}

pub(super) async fn create_file_config<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: FileConfigSaveReqVo,
) -> Result<i64> {
    let storage = req.storage.unwrap_or_default();
    let config = parse_client_config(storage, req.config.as_ref().expect("已校验"))?;
    let now = yudao_framework::common::util::time::now();
    let model = ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        name: Set(req.name.unwrap_or_default()),
        storage: Set(storage as i16),
        remark: Set(req.remark),
        master: Set(false),
        config: Set(config.to_json()?),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
    };
    yudao_framework::db::insert_get_id(db, model).await
}

/// 配置按库里原有的存储器解析（Java 如此），`storage` 字段仍按请求更新；`remark` 为 null 时不更新。
pub(super) async fn update_file_config<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: FileConfigSaveReqVo,
) -> Result<()> {
    let existing = validate_exists(db, req.id).await?;
    let config = parse_client_config(
        existing.storage.into(),
        req.config.as_ref().expect("已校验"),
    )?;
    let mut update = Entity::update_many()
        .col_expr(Column::Name, Expr::value(req.name.unwrap_or_default()))
        .col_expr(
            Column::Storage,
            Expr::value(i16::try_from(req.storage.unwrap_or_default()).map_err(Error::internal)?),
        )
        .col_expr(Column::Config, Expr::value(config.to_json()?))
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    if let Some(remark) = req.remark {
        update = update.col_expr(Column::Remark, Expr::value(remark));
    }
    update
        .filter(Column::Id.eq(existing.id))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?;
    Ok(())
}

/// 事务内：全部置为非 master，再把目标置为 master。同 Java 不加锁：校验之后目标被并发删除时，结果没有主配置。
pub(super) async fn update_file_config_master(
    db: &DatabaseConnection,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    let tx = db.begin().await?;
    validate_exists(&tx, Some(id)).await?;
    let now = yudao_framework::common::util::time::now();
    Entity::update_many()
        .col_expr(Column::Master, Expr::value(false))
        .col_expr(Column::Updater, Expr::value(operator.clone()))
        .col_expr(Column::UpdateTime, Expr::value(now))
        .filter(not_deleted(Entity))
        .exec(&tx)
        .await?;
    Entity::update_many()
        .col_expr(Column::Master, Expr::value(true))
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(Column::UpdateTime, Expr::value(now))
        .filter(Column::Id.eq(id))
        .filter(not_deleted(Entity))
        .exec(&tx)
        .await?;
    tx.commit().await?;
    Ok(())
}

/// 同 Java 没有事务和锁：校验之后目标被并发切成主配置时照样删除。
pub(super) async fn delete_file_config<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    if validate_exists(db, Some(id)).await?.master {
        return Err(Error::service(FILE_CONFIG_DELETE_FAIL_MASTER));
    }
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.eq(id))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn delete_file_config_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    let configs = alive()
        .filter(Column::Id.is_in(ids.iter().copied()))
        .all(db)
        .await?;
    for config in &configs {
        check_model(config)?;
    }
    if configs.iter().any(|config| config.master) {
        return Err(Error::service(FILE_CONFIG_DELETE_FAIL_MASTER));
    }
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_file_config_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: FileConfigPageQuery,
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(name) = query.name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(storage) = query.storage {
        select = select.filter(Column::Storage.eq(storage));
    }
    select = match query.create_time {
        [Some(begin), Some(end)] => select.filter(Column::CreateTime.between(begin, end)),
        [Some(begin), None] => select.filter(Column::CreateTime.gte(begin)),
        [None, Some(end)] => select.filter(Column::CreateTime.lte(end)),
        [None, None] => select,
    };
    let result = paginate(select.order_by_desc(Column::Id), db, page).await?;
    for model in &result.list {
        check_model(model)?;
    }
    Ok(result)
}

/// 读到该行时 `FileClientConfigTypeHandler` 解析 `config`：解析不了按系统异常（空白读成 null，不报错）。
fn check_model(model: &Model) -> Result<()> {
    ClientConfig::read_stored(&model.config).map(|_| ())
}

/// `createOrUpdateFileClient`：配置为 null（空白）时 Java 创建、更新都失败（系统异常）。
fn client_of(clients: &FileClients, config: &Model) -> Result<FileClient> {
    let parsed = ClientConfig::read_stored(&config.config)?
        .ok_or_else(|| Error::internal("文件配置的 config 为空"))?;
    clients.create_or_update(config.id, config.storage.into(), parsed)
}

/// `getFileClient(id)`：配置不存在时取本进程建过的客户端，没有建过时 Java 缓存加载出 null 而抛异常（500）。
pub(super) async fn get_file_client<C: ConnectionTrait>(
    db: &C,
    clients: &FileClients,
    id: Option<i64>,
) -> Result<FileClient> {
    let id = id.ok_or_else(|| Error::internal("客户端(null) 不能为空"))?;
    match select_by_id(db, id).await? {
        Some(config) => client_of(clients, &config),
        None => clients
            .get(id)
            .ok_or_else(|| Error::internal(format!("客户端({id}) 不能为空"))),
    }
}

/// `getMasterFileClient`。
pub(super) async fn get_master_file_client<C: ConnectionTrait>(
    db: &C,
    clients: &FileClients,
) -> Result<FileClient> {
    let config = select_one(alive().filter(Column::Master.eq(true)), db)
        .await?
        .ok_or_else(|| Error::internal("客户端(master) 不能为空"))?;
    client_of(clients, &config)
}

/// `testFileConfig`：上传一张示例图到 `public/<uuid>.jpg`，返回访问地址（不写 `infra_file`）。
pub(super) async fn test_file_config<C: ConnectionTrait>(
    db: &C,
    clients: &FileClients,
    operator: Option<String>,
    id: i64,
) -> Result<String> {
    validate_exists(db, Some(id)).await?;
    let content = include_bytes!("../../resources/erweima.jpg").to_vec();
    let path = format!("public/{}.jpg", uuid::Uuid::new_v4().simple());
    get_file_client(db, clients, Some(id))
        .await?
        .upload(db, content, &path, "image/jpeg", operator)
        .await
}

pub(super) fn config_value(model: &Model) -> Result<serde_json::Value> {
    Ok(ClientConfig::read_stored(&model.config)?
        .map_or(serde_json::Value::Null, |config| config.to_value()))
}
