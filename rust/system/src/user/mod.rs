//! 管理员用户与个人中心，对应 Java `UserController`、`UserProfileController`、`AdminUserServiceImpl`、`AdminUserMapper`。

mod dto;
pub(crate) mod handler;
pub(crate) mod import;
pub(crate) mod repo;
pub(crate) mod service;

pub(crate) use dto::UserSaveReqVo;
pub(crate) use handler::admin_router;
