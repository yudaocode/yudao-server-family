//! 租户分组，对应 Java `controller.admin.tenant`。

// 与 Java 分组对齐：tenant 分组下的 tenant 功能（之后同组还有 package）
#[allow(clippy::module_inception)]
mod tenant;

pub(crate) use tenant::admin_router;
