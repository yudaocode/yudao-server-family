use chrono::NaiveDateTime;
use serde::{Deserialize, Serialize};
use serde_json::value::RawValue;
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, in_enum_message, not_empty};

use super::params::{Param, TemplateParams, decode_params_column};
use crate::entity::{notify_message, notify_template};

/// Java `NotifyTemplateSaveReqVO`。`code` 只要求非 null（空串可以）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct NotifyTemplateSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub code: Option<String>,
    #[schema(required = true)]
    pub r#type: Option<i32>,
    #[schema(required = true)]
    pub nickname: Option<String>,
    #[schema(required = true)]
    pub content: Option<String>,
    #[schema(required = true)]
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
    /// `List<String>`：成员可以是 null（历史数据）。
    pub params: Option<Vec<Option<String>>>,
    pub status: i32,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<notify_template::Model> for NotifyTemplateRespVo {
    fn from(m: notify_template::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            // 服务层读到模板行时已校验过 params 列，读取失败的行不会走到这里
            params: decode_params_column(m.params.as_deref()).ok().flatten(),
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
    #[schema(required = true)]
    pub user_id: Option<i64>,
    #[schema(required = true)]
    pub user_type: Option<i32>,
    #[schema(required = true)]
    pub template_code: Option<String>,
    #[serde(default)]
    #[schema(value_type = Object)]
    pub template_params: TemplateParams,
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
    /// 存库的参数按 Jackson 的顺序与数字写法原样输出。
    #[schema(value_type = Object)]
    pub template_params: Option<Box<RawValue>>,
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
            template_params: serde_json::from_str::<Param>(&m.template_params)
                .ok()
                .and_then(|params| RawValue::from_string(params.to_json()).ok()),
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
