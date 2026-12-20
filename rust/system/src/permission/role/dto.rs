use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, in_enum_message, length, not_blank};

use crate::entity::role;

/// Java `RoleSaveReqVO`。
#[derive(Debug, Clone, Default, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct RoleSaveReqVo {
    pub id: Option<i64>,
    pub name: Option<String>,
    pub code: Option<String>,
    pub sort: Option<i32>,
    pub status: Option<i32>,
    pub remark: Option<String>,
}

impl Validate for RoleSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_blank(self.name.as_deref()), "角色名称不能为空")
            .check(
                "name",
                length(self.name.as_deref(), 0, 30),
                "角色名称长度不能超过 30 个字符",
            )
            .check("code", not_blank(self.code.as_deref()), "角色标志不能为空")
            .check(
                "code",
                length(self.code.as_deref(), 0, 100),
                "角色标志长度不能超过 100 个字符",
            )
            .check("sort", self.sort.is_some(), "显示顺序不能为空")
            .check("status", self.status.is_some(), "状态不能为空")
            .check(
                "remark",
                length(self.remark.as_deref(), 0, 500),
                "备注长度不能超过 500 个字符",
            );
        if let Err(message) = in_enum_message(self.status, &[0, 1], "状态必须是 {value}") {
            v.check("status", false, message);
        }
        v.finish()
    }
}

/// Java `RoleRespVO`。`dataScopeDeptIds` 为空串时 JacksonTypeHandler 读出 `null`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct RoleRespVo {
    pub id: JsonLong,
    pub name: String,
    pub code: String,
    pub sort: i32,
    pub status: i32,
    pub r#type: i32,
    pub remark: Option<String>,
    pub data_scope: i32,
    pub data_scope_dept_ids: Option<Vec<JsonLong>>,
    pub create_time: JsonDateTime,
}

impl From<role::Model> for RoleRespVo {
    fn from(role: role::Model) -> Self {
        let dept_ids = (!role.data_scope_dept_ids.trim().is_empty()).then(|| {
            crate::support::parse_long_set(Some(&role.data_scope_dept_ids))
                .into_iter()
                .map(JsonLong)
                .collect()
        });
        Self {
            id: JsonLong(role.id),
            name: role.name,
            code: role.code,
            sort: role.sort,
            status: role.status.into(),
            r#type: role.r#type.into(),
            remark: role.remark,
            data_scope: role.data_scope.into(),
            data_scope_dept_ids: dept_ids,
            create_time: JsonDateTime(role.create_time),
        }
    }
}
