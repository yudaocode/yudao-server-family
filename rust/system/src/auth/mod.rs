//! 管理端认证，对应 Java `AuthController`、`AdminAuthServiceImpl`。

mod dto;
pub(crate) mod handler;
mod qrcode;
mod register;
mod service;

pub(crate) use handler::admin_router;
pub(crate) use service::AuthService;
