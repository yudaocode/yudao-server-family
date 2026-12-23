use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, email, in_enum_message, length, not_blank};

use crate::entity::dept;

/// Java `DeptSaveReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct DeptSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    pub parent_id: Option<i64>,
    #[schema(required = true)]
    pub sort: Option<i32>,
    pub leader_user_id: Option<i64>,
    pub phone: Option<String>,
    pub email: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
}

impl Validate for DeptSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_blank(self.name.as_deref()), "部门名称不能为空")
            .check(
                "name",
                length(self.name.as_deref(), 0, 30),
                "部门名称长度不能超过 30 个字符",
            )
            .check("sort", self.sort.is_some(), "显示顺序不能为空")
            .check(
                "phone",
                length(self.phone.as_deref(), 0, 11),
                "联系电话长度不能超过11个字符",
            )
            .check("email", email(self.email.as_deref()), "邮箱格式不正确")
            .check(
                "email",
                length(self.email.as_deref(), 0, 50),
                "邮箱长度不能超过 50 个字符",
            )
            .check("status", self.status.is_some(), "状态不能为空");
        if let Err(message) = in_enum_message(self.status, &[0, 1], "修改状态必须是 {value}")
        {
            v.check("status", false, message);
        }
        v.finish()
    }
}

/// Java `DeptRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct DeptRespVo {
    pub id: JsonLong,
    pub name: String,
    pub parent_id: JsonLong,
    pub sort: i32,
    pub leader_user_id: Option<JsonLong>,
    pub phone: Option<String>,
    pub email: Option<String>,
    pub status: i32,
    pub create_time: JsonDateTime,
}

impl From<dept::Model> for DeptRespVo {
    fn from(dept: dept::Model) -> Self {
        Self {
            id: JsonLong(dept.id),
            name: dept.name,
            parent_id: JsonLong(dept.parent_id),
            sort: dept.sort,
            leader_user_id: dept.leader_user_id.map(JsonLong),
            phone: dept.phone,
            email: dept.email,
            status: dept.status.into(),
            create_time: JsonDateTime(dept.create_time),
        }
    }
}

/// Java `DeptSimpleRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct DeptSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
    pub parent_id: JsonLong,
}

impl From<dept::Model> for DeptSimpleRespVo {
    fn from(dept: dept::Model) -> Self {
        Self {
            id: JsonLong(dept.id),
            name: dept.name,
            parent_id: JsonLong(dept.parent_id),
        }
    }
}
