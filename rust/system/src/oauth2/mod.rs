//! OAuth2 客户端与令牌，对应 Java `service.oauth2` 与管理端 `controller/admin/oauth2`
//! （`OAuth2ClientController`、`OAuth2TokenController`）。OAuth2 开放接口（`OAuth2OpenController`）不在首版。

pub(crate) mod client;
mod dto;
pub(crate) mod handler;
pub(crate) mod token;

pub(crate) use handler::admin_router;
