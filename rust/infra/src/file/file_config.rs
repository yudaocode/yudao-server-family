//! 文件配置，对应 Java `FileConfigServiceImpl`、`FileConfigMapper`。`infra_file_config` 忽略租户。
//!
//! Java 用 Guava 缓存客户端（10 秒异步刷新）；这里每次按库里的配置现建客户端，配置改动立即生效。

use sea_orm::DatabaseConnection;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, IsolationLevel, QueryFilter,
    QueryOrder, QuerySelect, TransactionTrait,
};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::web::{paginate, validate};
use yudao_framework::{Error, Result};

use super::client::{ClientConfig, FileClient, Storage};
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
    Ok(yudao_framework::db::insert(db, model)
        .await?
        .exec_with_returning(db)
        .await?
        .id)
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
            Expr::value(req.storage.unwrap_or_default() as i16),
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

/// 事务内：全部置为非 master，再把目标置为 master。
pub(super) async fn update_file_config_master(
    db: &DatabaseConnection,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    // 等待删除事务放锁后，配置存在性校验必须读到已提交的删除结果。
    let tx = db
        .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
        .await?;
    // 按编号升序排他锁住全部存活行，与删除（锁目标行）的加锁顺序一致，避免死锁
    alive()
        .select_only()
        .column(Column::Id)
        .order_by_asc(Column::Id)
        .lock_exclusive()
        .into_tuple::<i64>()
        .all(&tx)
        .await?;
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

/// 事务内按编号升序排他锁住目标行再校验，与切换主配置（锁全部存活行）串行：切换先持锁时，删除等它提交后
/// 看到目标已是主配置而拒绝（Java 没有加锁，会把刚切成主配置的行删掉）。
pub(super) async fn delete_file_config(
    db: &DatabaseConnection,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    let tx = db.begin().await?;
    let config = alive()
        .filter(Column::Id.eq(id))
        .lock_exclusive()
        .one(&tx)
        .await?
        .ok_or_else(|| Error::service(FILE_CONFIG_NOT_EXISTS))?;
    check_model(&config)?;
    if config.master {
        return Err(Error::service(FILE_CONFIG_DELETE_FAIL_MASTER));
    }
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.eq(id))
        .exec(&tx)
        .await?;
    tx.commit().await?;
    Ok(())
}

pub(super) async fn delete_file_config_list(
    db: &DatabaseConnection,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    let tx = db.begin().await?;
    let configs = alive()
        .filter(Column::Id.is_in(ids.iter().copied()))
        .order_by_asc(Column::Id)
        .lock_exclusive()
        .all(&tx)
        .await?;
    for config in &configs {
        check_model(config)?;
    }
    if configs.iter().any(|config| config.master) {
        return Err(Error::service(FILE_CONFIG_DELETE_FAIL_MASTER));
    }
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(&tx)
        .await?;
    tx.commit().await?;
    Ok(())
}

pub(super) async fn get_file_config_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: FileConfigPageQuery,
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(name) = query.name.filter(|value| !value.is_empty()) {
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

/// `FileClientFactory`：配置为 null（空白）或与 `storage` 对应的配置类不一致时，Java 构造客户端失败（系统异常）。
fn client_of(config: &Model) -> Result<FileClient> {
    let parsed = ClientConfig::read_stored(&config.config)?
        .ok_or_else(|| Error::internal("文件配置的 config 为空"))?;
    if parsed.storage != Storage::of(config.storage.into()) {
        return Err(Error::internal("文件配置的 config 与存储器不一致"));
    }
    Ok(FileClient::new(config.id, parsed))
}

/// `getFileClient(id)`：配置不存在时 Java 缓存加载出 null 而抛异常（500）。
pub(super) async fn get_file_client<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
) -> Result<FileClient> {
    let config = match id {
        Some(id) => select_by_id(db, id).await?,
        None => None,
    };
    let config = config.ok_or_else(|| Error::internal(format!("客户端({id:?}) 不能为空")))?;
    client_of(&config)
}

/// 锁定配置行：DB 存储的上传取共享锁、删除取排他锁，让同一配置下的删除与进行中的上传串行
/// （见 `service` 模块文档）。只在事务内调用。
pub(super) async fn lock_config<C: ConnectionTrait>(
    db: &C,
    id: i64,
    exclusive: bool,
) -> Result<()> {
    let select = Entity::find_by_id(id).select_only().column(Column::Id);
    let select = if exclusive {
        select.lock_exclusive()
    } else {
        select.lock_shared()
    };
    select.into_tuple::<i64>().one(db).await?;
    Ok(())
}

/// `getMasterFileClient`。
pub(super) async fn get_master_file_client<C: ConnectionTrait>(db: &C) -> Result<FileClient> {
    let config = select_one(alive().filter(Column::Master.eq(true)), db)
        .await?
        .ok_or_else(|| Error::internal("客户端(master) 不能为空"))?;
    client_of(&config)
}

/// `testFileConfig`：上传一张示例图到 `public/<uuid>.jpg`，返回访问地址（不写 `infra_file`）。
pub(super) async fn test_file_config<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<String> {
    validate_exists(db, Some(id)).await?;
    let content = include_bytes!("../../resources/erweima.jpg").to_vec();
    let path = format!("public/{}.jpg", uuid::Uuid::new_v4().simple());
    get_file_client(db, Some(id))
        .await?
        .upload(db, content, &path, "image/jpeg", operator)
        .await
}

pub(super) fn config_value(model: &Model) -> Result<serde_json::Value> {
    Ok(ClientConfig::read_stored(&model.config)?
        .map_or(serde_json::Value::Null, |config| config.to_value()))
}
