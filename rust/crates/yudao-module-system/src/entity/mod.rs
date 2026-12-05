//! 本 crate 共用的 SeaORM entity。`deleted` 列不映射。

pub(crate) mod dept;
pub(crate) mod dict_data;
pub(crate) mod dict_type;
pub(crate) mod login_log;
pub(crate) mod mail_account;
pub(crate) mod mail_log;
pub(crate) mod mail_template;
pub(crate) mod menu;
pub(crate) mod notice;
pub(crate) mod notify_message;
pub(crate) mod notify_template;
pub(crate) mod oauth2_access_token;
pub(crate) mod oauth2_client;
pub(crate) mod oauth2_refresh_token;
pub(crate) mod operate_log;
pub(crate) mod post;
pub(crate) mod role;
pub(crate) mod role_menu;
pub(crate) mod tenant;
pub(crate) mod tenant_package;
pub(crate) mod user;
pub(crate) mod user_post;
pub(crate) mod user_role;
