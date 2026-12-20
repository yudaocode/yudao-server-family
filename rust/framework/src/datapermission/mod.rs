//! 数据权限，对应 Java `yudao-spring-boot-starter-biz-data-permission`。目前只有部门数据权限（`dept`）。

mod dept;

pub use dept::{DataScope, DeptDataPermission};
