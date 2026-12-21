use serde::Deserialize;
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::java_set::JavaLongSet;
use yudao_framework::common::validation::{Violations, in_enum_message};

/// Java `PermissionAssignRoleMenuReqVO`。`menuIds` 显式传 `null` 时 Java 在 `removeIf` 处 NPE。
/// 集合按 Java `HashSet` 保存成员与遍历顺序，成员可为 `null`（`""` 按 Jackson 规则也是 `null`）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct PermissionAssignRoleMenuReqVo {
    pub role_id: Option<i64>,
    #[serde(default = "empty_some")]
    pub menu_ids: Option<JavaLongSet>,
}

/// 字段初值为空集合（Java `= Collections.emptySet()`）：缺省得空集合，显式 `null` 得 `None`。
fn empty_some() -> Option<JavaLongSet> {
    Some(JavaLongSet::default())
}

impl Validate for PermissionAssignRoleMenuReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("roleId", self.role_id.is_some(), "角色编号不能为空");
        v.finish()
    }
}

/// Java `PermissionAssignRoleDataScopeReqVO`。`dataScopeDeptIds` 缺省为空集合，显式 `null` 时 Java
/// `updateById` 跳过该列。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct PermissionAssignRoleDataScopeReqVo {
    pub role_id: Option<i64>,
    pub data_scope: Option<i32>,
    #[serde(default = "empty_some")]
    pub data_scope_dept_ids: Option<JavaLongSet>,
}

impl Validate for PermissionAssignRoleDataScopeReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("roleId", self.role_id.is_some(), "角色编号不能为空")
            .check("dataScope", self.data_scope.is_some(), "数据范围不能为空");
        if let Err(message) =
            in_enum_message(self.data_scope, &[1, 2, 3, 4, 5], "数据范围必须是 {value}")
        {
            v.check("dataScope", false, message);
        }
        v.finish()
    }
}

/// Java `PermissionAssignUserRoleReqVO`。`roleIds` 显式 `null` 按空集合（`CollUtil.emptyIfNull`）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct PermissionAssignUserRoleReqVo {
    pub user_id: Option<i64>,
    #[serde(default)]
    pub role_ids: Option<JavaLongSet>,
}

impl Validate for PermissionAssignUserRoleReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("userId", self.user_id.is_some(), "用户编号不能为空");
        v.finish()
    }
}
