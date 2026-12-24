//! 数据源配置的设置与增删改，对应 Java `DataSourceConfigServiceImpl`。

use sea_orm::sea_query::Expr;
use sea_orm::{ActiveValue::Set, ColumnTrait, DatabaseConnection, EntityTrait, QueryFilter};
use yudao_framework::db::{mark_deleted_by, not_deleted};
use yudao_framework::{Error, Result};

use super::dto::DataSourceConfigSaveReqVo;
use super::jdbc::is_connection_ok;
use super::repo::select_by_id;
use crate::InfraCtx;
use crate::entity::data_source_config::{ActiveModel, Column, Entity};
use crate::enums::error_code::{DATA_SOURCE_CONFIG_NOT_EXISTS, DATA_SOURCE_CONFIG_NOT_OK};

/// 数据源配置模块的设置：主库连接串与字段加密密钥。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Clone)]
pub(crate) struct DataSourceSettings {
    pub master_url: Option<String>,
    pub encryptor_password: String,
}

impl Default for DataSourceSettings {
    fn default() -> Self {
        Self {
            master_url: None,
            encryptor_password: yudao_framework::db::encrypt::DEFAULT_ENCRYPTOR_PASSWORD.into(),
        }
    }
}

async fn validate_connection_ok(url: &str, username: &str, password: &str) -> Result<()> {
    if is_connection_ok(url, username, password).await {
        Ok(())
    } else {
        Err(Error::service(DATA_SOURCE_CONFIG_NOT_OK))
    }
}

fn encrypt(settings: &DataSourceSettings, password: &str) -> Result<String> {
    yudao_framework::db::encrypt::encrypt(password, &settings.encryptor_password)
        .map_err(Error::internal)
}

pub(super) async fn create_data_source_config(
    ctx: &InfraCtx,
    operator: Option<String>,
    req: DataSourceConfigSaveReqVo,
) -> Result<i64> {
    let (name, url, username, password) = (
        req.name.unwrap_or_default(),
        req.url.unwrap_or_default(),
        req.username.unwrap_or_default(),
        req.password.unwrap_or_default(),
    );
    validate_connection_ok(&url, &username, &password).await?;
    let now = yudao_framework::common::util::time::now();
    let model = ActiveModel {
        id: yudao_framework::db::request_id(ctx.db.get_database_backend(), req.id),
        name: Set(name),
        url: Set(url),
        username: Set(username),
        password: Set(encrypt(&ctx.datasource, &password)?),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    yudao_framework::db::insert_get_id(&ctx.db, model).await
}

pub(super) async fn update_data_source_config(
    ctx: &InfraCtx,
    operator: Option<String>,
    req: DataSourceConfigSaveReqVo,
) -> Result<()> {
    let Some(id) = req.id else {
        return Err(Error::service(DATA_SOURCE_CONFIG_NOT_EXISTS));
    };
    if select_by_id(&ctx.db, id).await?.is_none() {
        return Err(Error::service(DATA_SOURCE_CONFIG_NOT_EXISTS));
    }
    let (name, url, username, password) = (
        req.name.unwrap_or_default(),
        req.url.unwrap_or_default(),
        req.username.unwrap_or_default(),
        req.password.unwrap_or_default(),
    );
    validate_connection_ok(&url, &username, &password).await?;
    Entity::update_many()
        .col_expr(Column::Name, Expr::value(name))
        .col_expr(Column::Url, Expr::value(url))
        .col_expr(Column::Username, Expr::value(username))
        .col_expr(
            Column::Password,
            Expr::value(encrypt(&ctx.datasource, &password)?),
        )
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        )
        .filter(Column::Id.eq(id))
        .filter(not_deleted(Entity))
        .exec(&ctx.db)
        .await?;
    Ok(())
}

/// `deleteById`/`deleteByIds`：带更新填充（updater 为删除人，update_time 为应用时钟）。
pub(super) async fn delete_data_source_config_list(
    db: &DatabaseConnection,
    ids: &[i64],
    operator: Option<String>,
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}
