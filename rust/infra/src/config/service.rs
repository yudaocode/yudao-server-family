//! Java `ConfigServiceImpl`：没有事务和缓存。

use sea_orm::{ActiveValue::Set, ConnectionTrait};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::{Error, Result};

use super::dto::ConfigSaveReqVo;
use super::repo::{self, ConfigPageQuery};
use crate::entity::config::{self, Column};
use crate::enums::config_type;
use crate::enums::error_code::{
    CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE, CONFIG_GET_VALUE_ERROR_IF_VISIBLE, CONFIG_KEY_DUPLICATE,
    CONFIG_NOT_EXISTS,
};

async fn validate_exists<C: ConnectionTrait>(db: &C, id: i64) -> Result<config::Model> {
    repo::select_by_id(db, id)
        .await?
        .ok_or_else(|| Error::service(CONFIG_NOT_EXISTS))
}

async fn validate_key_unique<C: ConnectionTrait>(db: &C, id: Option<i64>, key: &str) -> Result<()> {
    match repo::select_by_key(db, key).await? {
        Some(config) if Some(config.id) != id => Err(Error::service(CONFIG_KEY_DUPLICATE)),
        _ => Ok(()),
    }
}

/// 新建的配置一律为自定义类型。
pub(super) async fn create_config<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: ConfigSaveReqVo,
) -> Result<i64> {
    let key = req.key.unwrap_or_default();
    validate_key_unique(db, None, &key).await?;
    let model = config::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        category: Set(req.category.unwrap_or_default()),
        r#type: Set(config_type::CUSTOM),
        name: Set(req.name.unwrap_or_default()),
        config_key: Set(key),
        value: Set(req.value.unwrap_or_default()),
        visible: Set(req.visible.unwrap_or_default()),
        remark: Set(req.remark),
        ..Default::default()
    };
    Ok(repo::insert(db, model, operator).await?.id)
}

/// 内置配置也允许修改（包括 key），类型不变。
pub(super) async fn update_config<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: ConfigSaveReqVo,
) -> Result<()> {
    let id = req.id.unwrap_or_default();
    if req.id.is_some() {
        validate_exists(db, id).await?;
    }
    let key = req.key.unwrap_or_default();
    validate_key_unique(db, req.id, &key).await?;
    let mut columns: Vec<(Column, sea_orm::Value)> = vec![(Column::ConfigKey, key.into())];
    for (column, value) in [
        (Column::Category, req.category),
        (Column::Name, req.name),
        (Column::Value, req.value),
        (Column::Remark, req.remark),
    ] {
        if let Some(value) = value {
            columns.push((column, value.into()));
        }
    }
    if let Some(visible) = req.visible {
        columns.push((Column::Visible, visible.into()));
    }
    repo::update_by_id(db, id, columns, operator).await?;
    Ok(())
}

pub(super) async fn delete_config<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    let config = validate_exists(db, id).await?;
    if config.r#type == config_type::SYSTEM {
        return Err(Error::service(CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE));
    }
    repo::delete_by_ids(db, &[id], operator).await?;
    Ok(())
}

/// 有任一内置配置时整体拒绝。
pub(super) async fn delete_config_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if repo::select_by_ids(db, ids)
        .await?
        .iter()
        .any(|config| config.r#type == config_type::SYSTEM)
    {
        return Err(Error::service(CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE));
    }
    repo::delete_by_ids(db, ids, operator).await?;
    Ok(())
}

pub(super) async fn get_config<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<config::Model>> {
    repo::select_by_id(db, id).await
}

/// Java `ConfigController#getConfigKey`：不存在为 `null`；不可见时报错。
pub(super) async fn get_config_value_by_key<C: ConnectionTrait>(
    db: &C,
    key: &str,
) -> Result<Option<String>> {
    let Some(config) = repo::select_by_key(db, key).await? else {
        return Ok(None);
    };
    if !config.visible {
        return Err(Error::service(CONFIG_GET_VALUE_ERROR_IF_VISIBLE));
    }
    Ok(Some(config.value))
}

/// Java `ConfigApi#getConfigValueByKey`：其它模块读取配置值，不看可见性；不存在为 `None`。
pub(crate) async fn get_config_value_for_api<C: ConnectionTrait>(
    db: &C,
    key: &str,
) -> Result<Option<String>> {
    Ok(repo::select_by_key(db, key)
        .await?
        .map(|config| config.value))
}

pub(super) async fn get_config_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: ConfigPageQuery,
) -> Result<PageResult<config::Model>> {
    repo::select_page(db, page, query).await
}
