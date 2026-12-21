//! 社交登录：社交客户端、社交用户与绑定、授权地址与授权码登录，对应 Java `SocialClientController`、
//! `SocialUserController`、`SocialClientServiceImpl`、`SocialUserServiceImpl` 与 JustAuth。
//!
//! 未移植：微信公众号 JS-SDK 签名、小程序手机号/小程序码/订阅消息/发货信息等微信 API（`SocialClientApi`），
//! 以及 `send-subscribe-message` 测试接口。

pub(crate) mod dto;
pub(crate) mod handler;
pub(crate) mod provider;
pub(crate) mod service;

pub(crate) use handler::admin_router;
pub(crate) use provider::SocialHttp;
