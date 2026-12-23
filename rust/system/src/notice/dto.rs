use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, length, not_blank};

use crate::entity::notice;

/// Java `NoticeSaveReqVO`。`content`、`status` 没有校验：`content` 为空时创建时按列非空约束报系统异常（与 Java 一致）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct NoticeSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub title: Option<String>,
    #[schema(required = true)]
    pub r#type: Option<i32>,
    pub content: Option<String>,
    pub status: Option<i32>,
}

impl Validate for NoticeSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check(
            "title",
            not_blank(self.title.as_deref()),
            "公告标题不能为空",
        )
        .check(
            "title",
            length(self.title.as_deref(), 0, 50),
            "公告标题不能超过50个字符",
        )
        .check("type", self.r#type.is_some(), "公告类型不能为空");
        v.finish()
    }
}

/// Java `NoticeRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct NoticeRespVo {
    pub id: JsonLong,
    pub title: String,
    pub r#type: i32,
    pub content: String,
    pub status: i32,
    pub create_time: JsonDateTime,
}

impl From<notice::Model> for NoticeRespVo {
    fn from(m: notice::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            title: m.title,
            r#type: m.r#type.into(),
            content: m.content,
            status: m.status.into(),
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// 推送内容：Java 把 `NoticeDO` 转成 JSON 字符串（空字段不输出，没有 `tenantId`）。
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct NoticePushContent {
    pub id: JsonLong,
    pub title: String,
    pub r#type: i32,
    pub content: String,
    pub status: i32,
    pub create_time: JsonDateTime,
    pub update_time: JsonDateTime,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub creator: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub updater: Option<String>,
    pub deleted: bool,
}

impl From<notice::Model> for NoticePushContent {
    fn from(m: notice::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            title: m.title,
            r#type: m.r#type.into(),
            content: m.content,
            status: m.status.into(),
            create_time: JsonDateTime(m.create_time),
            update_time: JsonDateTime(m.update_time),
            creator: m.creator,
            updater: m.updater,
            deleted: false,
        }
    }
}
