use std::collections::BTreeMap;

use chrono::NaiveDateTime;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, in_enum_message, not_empty};

use crate::entity::{notify_message, notify_template};

/// Java `NotifyTemplateSaveReqVO`。`code` 只要求非 null（空串可以）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct NotifyTemplateSaveReqVo {
    pub id: Option<i64>,
    pub name: Option<String>,
    pub code: Option<String>,
    pub r#type: Option<i32>,
    pub nickname: Option<String>,
    pub content: Option<String>,
    pub status: Option<i32>,
    pub remark: Option<String>,
}

impl Validate for NotifyTemplateSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_empty(self.name.as_deref()), "模版名称不能为空")
            .check("code", self.code.is_some(), "模版编码不能为空")
            .check("type", self.r#type.is_some(), "模版类型不能为空")
            .check(
                "nickname",
                not_empty(self.nickname.as_deref()),
                "发送人名称不能为空",
            )
            .check(
                "content",
                not_empty(self.content.as_deref()),
                "模版内容不能为空",
            )
            .check("status", self.status.is_some(), "状态不能为空");
        if let Err(message) = in_enum_message(self.status, &[0, 1], "状态必须是 {value}") {
            v.check("status", false, message);
        }
        v.finish()
    }
}

/// Java `NotifyTemplateRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct NotifyTemplateRespVo {
    pub id: JsonLong,
    pub name: String,
    pub code: String,
    pub r#type: i32,
    pub nickname: String,
    pub content: String,
    pub params: Option<Vec<String>>,
    pub status: i32,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<notify_template::Model> for NotifyTemplateRespVo {
    fn from(m: notify_template::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            params: m
                .params
                .as_deref()
                .and_then(|json| serde_json::from_str(json).ok()),
            name: m.name,
            code: m.code,
            r#type: m.r#type.into(),
            nickname: m.nickname,
            content: m.content,
            status: m.status.into(),
            remark: m.remark,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// 精简模板 `{id, name, code}`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct NotifyTemplateSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
    pub code: String,
}

/// Java `NotifyTemplateSendReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct NotifyTemplateSendReqVo {
    pub user_id: Option<i64>,
    pub user_type: Option<i32>,
    pub template_code: Option<String>,
    #[schema(value_type = Object)]
    pub template_params: Option<BTreeMap<String, serde_json::Value>>,
}

impl Validate for NotifyTemplateSendReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("userId", self.user_id.is_some(), "用户id不能为空")
            .check("userType", self.user_type.is_some(), "用户类型不能为空")
            .check(
                "templateCode",
                not_empty(self.template_code.as_deref()),
                "模板编码不能为空",
            );
        v.finish()
    }
}

/// Java `NotifyMessageRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct NotifyMessageRespVo {
    pub id: JsonLong,
    pub user_id: JsonLong,
    pub user_type: i32,
    pub template_id: JsonLong,
    pub template_code: String,
    pub template_nickname: String,
    pub template_content: String,
    pub template_type: i32,
    #[schema(value_type = Object)]
    pub template_params: serde_json::Value,
    pub read_status: bool,
    pub read_time: Option<JsonDateTime>,
    pub create_time: JsonDateTime,
}

impl From<notify_message::Model> for NotifyMessageRespVo {
    fn from(m: notify_message::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            user_id: JsonLong(m.user_id),
            user_type: m.user_type.into(),
            template_id: JsonLong(m.template_id),
            template_code: m.template_code,
            template_nickname: m.template_nickname,
            template_content: m.template_content,
            template_type: m.template_type,
            template_params: serde_json::from_str(&m.template_params)
                .unwrap_or(serde_json::Value::Null),
            read_status: m.read_status,
            read_time: m.read_time.map(JsonDateTime),
            create_time: JsonDateTime(m.create_time),
        }
    }
}

pub(super) struct TemplatePageQuery {
    pub code: Option<String>,
    pub name: Option<String>,
    pub status: Option<i32>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

pub(super) struct MessagePageQuery {
    pub user_id: Option<i64>,
    pub user_type: Option<i32>,
    pub template_code: Option<String>,
    pub template_type: Option<i32>,
    pub create_time: [Option<NaiveDateTime>; 2],
}
