//! OAuth2 客户端，对应 Java `OAuth2ClientServiceImpl#validOAuthClientFromCache`（单参数版本）。
//!
//! `system_oauth2_client` 是忽略租户的表。Java 以 `oauth_client:{clientId}` 缓存 1 小时；这里每次查库。

use sea_orm::{ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter};
use yudao_framework::db::not_deleted;
use yudao_framework::{Error, Result};

use crate::entity::oauth2_client::{Column, Entity, Model};
use crate::enums::common_status;
use crate::error_code::{OAUTH2_CLIENT_DISABLE, OAUTH2_CLIENT_NOT_EXISTS};

/// 默认客户端编号，对应 Java `OAuth2ClientConstants.CLIENT_ID_DEFAULT`。
pub(crate) const CLIENT_ID_DEFAULT: &str = "default";

pub(crate) async fn valid_client<C: ConnectionTrait>(db: &C, client_id: &str) -> Result<Model> {
    let client = Entity::find()
        .filter(Column::ClientId.eq(client_id))
        .filter(not_deleted(Entity))
        .one(db)
        .await?
        .ok_or_else(|| Error::service(OAUTH2_CLIENT_NOT_EXISTS))?;
    if client.status == common_status::DISABLE {
        return Err(Error::service(OAUTH2_CLIENT_DISABLE));
    }
    Ok(client)
}
