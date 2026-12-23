use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, in_enum, length, not_blank};

use crate::entity::post;

/// Java `PostSaveReqVO`。`status` 只有 `@InEnum`，为空时插入会因列非空报系统异常（与 Java 一致）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct PostSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub code: Option<String>,
    #[schema(required = true)]
    pub sort: Option<i32>,
    pub status: Option<i32>,
    pub remark: Option<String>,
}

impl Validate for PostSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_blank(self.name.as_deref()), "岗位名称不能为空")
            .check(
                "name",
                length(self.name.as_deref(), 0, 50),
                "岗位名称长度不能超过 50 个字符",
            )
            .check("code", not_blank(self.code.as_deref()), "岗位编码不能为空")
            .check(
                "code",
                length(self.code.as_deref(), 0, 64),
                "岗位编码长度不能超过64个字符",
            )
            .check("sort", self.sort.is_some(), "显示顺序不能为空");
        if let Err(message) = in_enum(self.status, &[0, 1]) {
            v.check("status", false, message);
        }
        v.finish()
    }
}

/// Java `PostRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct PostRespVo {
    pub id: JsonLong,
    pub name: String,
    pub code: String,
    pub sort: i32,
    pub status: i32,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<post::Model> for PostRespVo {
    fn from(post: post::Model) -> Self {
        Self {
            id: JsonLong(post.id),
            name: post.name,
            code: post.code,
            sort: post.sort,
            status: post.status.into(),
            remark: post.remark,
            create_time: JsonDateTime(post.create_time),
        }
    }
}

/// Java `PostSimpleRespVO`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct PostSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
}
