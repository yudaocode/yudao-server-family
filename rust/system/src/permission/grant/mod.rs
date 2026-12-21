//! 授权，对应 Java `PermissionController` 与 `PermissionServiceImpl` 的分配方法：角色菜单、角色数据范围、用户角色。
//!
//! 文件：`handler`（接口）、`dto`（请求 VO）、`service`（授权的写入）。角色、菜单与权限判定共用父层的 `service`。

mod dto;
pub(crate) mod handler;
pub(crate) mod service;

pub(crate) use handler::admin_router;
