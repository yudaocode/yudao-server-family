use std::collections::BTreeMap;

use chrono::NaiveDateTime;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, url};

use crate::entity::{sms_channel, sms_log, sms_template};

// ========== 短信渠道 ==========

/// Java `SmsChannelSaveReqVO`。含 API 密钥，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SmsChannelSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub signature: Option<String>,
    #[schema(required = true)]
    pub code: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
    pub remark: Option<String>,
    #[schema(required = true)]
    pub api_key: Option<String>,
    pub api_secret: Option<String>,
    pub callback_url: Option<String>,
}

impl Validate for SmsChannelSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("signature", self.signature.is_some(), "短信签名不能为空")
            .check("code", self.code.is_some(), "渠道编码不能为空")
            .check("status", self.status.is_some(), "启用状态不能为空")
            .check("apiKey", self.api_key.is_some(), "短信 API 的账号不能为空")
            .check(
                "callbackUrl",
                url(self.callback_url.as_deref()),
                "回调 URL 格式不正确",
            );
        v.finish()
    }
}

/// Java `SmsChannelRespVO`，与 Java 一样明文返回 `apiSecret`（管理端编辑表单回显）。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SmsChannelRespVo {
    pub id: JsonLong,
    pub signature: String,
    pub code: String,
    pub status: i32,
    pub remark: Option<String>,
    pub api_key: String,
    pub api_secret: Option<String>,
    pub callback_url: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<sms_channel::Model> for SmsChannelRespVo {
    fn from(m: sms_channel::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            signature: m.signature,
            code: m.code,
            status: m.status.into(),
            remark: m.remark,
            api_key: m.api_key,
            api_secret: m.api_secret,
            callback_url: m.callback_url,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// 精简渠道 `{id, signature, code}`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct SmsChannelSimpleRespVo {
    pub id: JsonLong,
    pub signature: String,
    pub code: String,
}

pub(super) struct ChannelPageQuery {
    pub status: Option<i32>,
    pub signature: Option<String>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

// ========== 短信模板 ==========

/// Java `SmsTemplateSaveReqVO`：各字段只要求非 null。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SmsTemplateSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub r#type: Option<i32>,
    #[schema(required = true)]
    pub status: Option<i32>,
    #[schema(required = true)]
    pub code: Option<String>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub content: Option<String>,
    pub remark: Option<String>,
    #[schema(required = true)]
    pub api_template_id: Option<String>,
    #[schema(required = true)]
    pub channel_id: Option<i64>,
}

impl Validate for SmsTemplateSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("type", self.r#type.is_some(), "短信类型不能为空")
            .check("status", self.status.is_some(), "开启状态不能为空")
            .check("code", self.code.is_some(), "模板编码不能为空")
            .check("name", self.name.is_some(), "模板名称不能为空")
            .check("content", self.content.is_some(), "模板内容不能为空")
            .check(
                "apiTemplateId",
                self.api_template_id.is_some(),
                "短信 API 的模板编号不能为空",
            )
            .check(
                "channelId",
                self.channel_id.is_some(),
                "短信渠道编号不能为空",
            );
        v.finish()
    }
}

/// Java `SmsTemplateRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SmsTemplateRespVo {
    pub id: JsonLong,
    pub r#type: i32,
    pub status: i32,
    pub code: String,
    pub name: String,
    pub content: String,
    pub params: Option<Vec<String>>,
    pub remark: Option<String>,
    pub api_template_id: String,
    pub channel_id: JsonLong,
    pub channel_code: String,
    pub create_time: JsonDateTime,
}

impl From<sms_template::Model> for SmsTemplateRespVo {
    fn from(m: sms_template::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            r#type: m.r#type.into(),
            status: m.status.into(),
            params: serde_json::from_str(&m.params).ok(),
            code: m.code,
            name: m.name,
            content: m.content,
            remark: m.remark,
            api_template_id: m.api_template_id,
            channel_id: JsonLong(m.channel_id),
            channel_code: m.channel_code,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// 精简模板 `{id, name, code}`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct SmsTemplateSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
    pub code: String,
}

/// Java `SmsTemplateSendReqVO`：手机号只要求非 null，不校验格式（Java 现状）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SmsTemplateSendReqVo {
    #[schema(required = true)]
    pub mobile: Option<String>,
    #[schema(required = true)]
    pub template_code: Option<String>,
    #[schema(value_type = Object)]
    pub template_params: Option<BTreeMap<String, serde_json::Value>>,
}

impl Validate for SmsTemplateSendReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("mobile", self.mobile.is_some(), "手机号不能为空")
            .check(
                "templateCode",
                self.template_code.is_some(),
                "模板编码不能为空",
            );
        v.finish()
    }
}

pub(super) struct TemplatePageQuery {
    pub r#type: Option<i32>,
    pub status: Option<i32>,
    pub code: Option<String>,
    pub content: Option<String>,
    pub api_template_id: Option<String>,
    pub channel_id: Option<i64>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

// ========== 短信日志 ==========

/// Java `SmsLogRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SmsLogRespVo {
    pub id: JsonLong,
    pub channel_id: JsonLong,
    pub channel_code: String,
    pub template_id: JsonLong,
    pub template_code: String,
    pub template_type: i32,
    pub template_content: String,
    #[schema(value_type = Object)]
    pub template_params: serde_json::Value,
    pub api_template_id: String,
    pub mobile: String,
    pub user_id: Option<JsonLong>,
    pub user_type: Option<i32>,
    pub send_status: i32,
    pub send_time: Option<JsonDateTime>,
    pub api_send_code: Option<String>,
    pub api_send_msg: Option<String>,
    pub api_request_id: Option<String>,
    pub api_serial_no: Option<String>,
    pub receive_status: i32,
    pub receive_time: Option<JsonDateTime>,
    pub api_receive_code: Option<String>,
    pub api_receive_msg: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<sms_log::Model> for SmsLogRespVo {
    fn from(m: sms_log::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            channel_id: JsonLong(m.channel_id),
            channel_code: m.channel_code,
            template_id: JsonLong(m.template_id),
            template_code: m.template_code,
            template_type: m.template_type.into(),
            template_content: m.template_content,
            template_params: serde_json::from_str(&m.template_params)
                .unwrap_or(serde_json::Value::Null),
            api_template_id: m.api_template_id,
            mobile: m.mobile,
            user_id: m.user_id.map(JsonLong),
            user_type: m.user_type.map(Into::into),
            send_status: m.send_status.into(),
            send_time: m.send_time.map(JsonDateTime),
            api_send_code: m.api_send_code,
            api_send_msg: m.api_send_msg,
            api_request_id: m.api_request_id,
            api_serial_no: m.api_serial_no,
            receive_status: m.receive_status.into(),
            receive_time: m.receive_time.map(JsonDateTime),
            api_receive_code: m.api_receive_code,
            api_receive_msg: m.api_receive_msg,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

pub(super) struct LogPageQuery {
    pub channel_id: Option<i64>,
    pub template_id: Option<i64>,
    pub mobile: Option<String>,
    pub send_status: Option<i32>,
    pub send_time: [Option<NaiveDateTime>; 2],
    pub receive_status: Option<i32>,
    pub receive_time: [Option<NaiveDateTime>; 2],
}
