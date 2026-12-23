use std::collections::BTreeMap;

use chrono::NaiveDateTime;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, email, not_empty};

use crate::entity::{mail_account, mail_log, mail_template};

// ========== 邮箱账号 ==========

/// Java `MailAccountSaveReqVO`。含 SMTP 密码，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MailAccountSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub mail: Option<String>,
    #[schema(required = true)]
    pub username: Option<String>,
    #[schema(required = true)]
    pub password: Option<String>,
    #[schema(required = true)]
    pub host: Option<String>,
    #[schema(required = true)]
    pub port: Option<i32>,
    #[schema(required = true)]
    pub ssl_enable: Option<bool>,
    #[schema(required = true)]
    pub starttls_enable: Option<bool>,
    #[schema(required = true)]
    pub timeout: Option<i32>,
}

impl Validate for MailAccountSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("mail", self.mail.is_some(), "邮箱不能为空")
            .check("mail", email(self.mail.as_deref()), "必须是 Email 格式")
            .check("username", self.username.is_some(), "用户名不能为空")
            .check("password", self.password.is_some(), "密码必填")
            .check("host", self.host.is_some(), "SMTP 服务器域名不能为空")
            .check("port", self.port.is_some(), "SMTP 服务器端口不能为空")
            .check("sslEnable", self.ssl_enable.is_some(), "是否开启 ssl 必填")
            .check(
                "starttlsEnable",
                self.starttls_enable.is_some(),
                "是否开启 starttls 必填",
            )
            .check("timeout", self.timeout.is_some(), "SMTP 读取超时不能为空")
            .check(
                "timeout",
                self.timeout.is_none_or(|timeout| timeout >= 0),
                "SMTP 读取超时不能小于 0",
            )
            .check(
                "timeout",
                self.timeout.is_none_or(|timeout| timeout <= 65535),
                "SMTP 读取超时不能大于 65535",
            );
        v.finish()
    }
}

/// Java `MailAccountRespVO`，与 Java 一样明文返回密码（管理端编辑表单回显）。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MailAccountRespVo {
    pub id: JsonLong,
    pub mail: String,
    pub username: String,
    pub password: String,
    pub host: String,
    pub port: i32,
    pub ssl_enable: bool,
    pub starttls_enable: bool,
    pub timeout: i32,
    pub create_time: JsonDateTime,
}

impl From<mail_account::Model> for MailAccountRespVo {
    fn from(m: mail_account::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            mail: m.mail,
            username: m.username,
            password: m.password,
            host: m.host,
            port: m.port,
            ssl_enable: m.ssl_enable,
            starttls_enable: m.starttls_enable,
            timeout: m.timeout,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// 精简账号 `{id, mail}`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct MailAccountSimpleRespVo {
    pub id: JsonLong,
    pub mail: String,
}

pub(super) struct AccountPageQuery {
    pub mail: Option<String>,
    pub username: Option<String>,
}

// ========== 邮件模板 ==========

/// Java `MailTemplateSaveReqVO`。`name`、`code` 只要求非 null；`title`、`content` 要求非空。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MailTemplateSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub code: Option<String>,
    #[schema(required = true)]
    pub account_id: Option<i64>,
    pub nickname: Option<String>,
    #[schema(required = true)]
    pub title: Option<String>,
    #[schema(required = true)]
    pub content: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
    pub remark: Option<String>,
}

impl Validate for MailTemplateSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", self.name.is_some(), "名称不能为空")
            .check("code", self.code.is_some(), "模版编号不能为空")
            .check(
                "accountId",
                self.account_id.is_some(),
                "发送的邮箱账号编号不能为空",
            )
            .check("title", not_empty(self.title.as_deref()), "标题不能为空")
            .check(
                "content",
                not_empty(self.content.as_deref()),
                "内容不能为空",
            )
            .check("status", self.status.is_some(), "状态不能为空");
        v.finish()
    }
}

/// Java `MailTemplateRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MailTemplateRespVo {
    pub id: JsonLong,
    pub name: String,
    pub code: String,
    pub account_id: JsonLong,
    pub nickname: Option<String>,
    pub title: String,
    pub content: String,
    pub params: Option<Vec<String>>,
    pub status: i32,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<mail_template::Model> for MailTemplateRespVo {
    fn from(m: mail_template::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            params: serde_json::from_str(&m.params).ok(),
            name: m.name,
            code: m.code,
            account_id: JsonLong(m.account_id),
            nickname: m.nickname,
            title: m.title,
            content: m.content,
            status: m.status.into(),
            remark: m.remark,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// 精简模板 `{id, name, code}`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct MailTemplateSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
    pub code: String,
}

/// Java `MailTemplateSendReqVO`。列表元素可以是 null（Java 发送时按非法邮箱丢弃）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MailTemplateSendReqVo {
    pub to_mails: Option<Vec<Option<String>>>,
    pub cc_mails: Option<Vec<Option<String>>>,
    pub bcc_mails: Option<Vec<Option<String>>>,
    #[schema(required = true)]
    pub template_code: Option<String>,
    #[schema(value_type = Object)]
    pub template_params: Option<BTreeMap<String, serde_json::Value>>,
}

impl Validate for MailTemplateSendReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check(
            "toMails",
            self.to_mails
                .as_ref()
                .is_some_and(|mails| !mails.is_empty()),
            "接收邮箱不能为空",
        )
        .check(
            "templateCode",
            self.template_code.is_some(),
            "模板编码不能为空",
        );
        v.finish()
    }
}

pub(super) struct TemplatePageQuery {
    pub status: Option<i32>,
    pub code: Option<String>,
    pub name: Option<String>,
    pub account_id: Option<i64>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

// ========== 邮件日志 ==========

/// Java `MailLogRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MailLogRespVo {
    pub id: JsonLong,
    pub user_id: Option<JsonLong>,
    pub user_type: Option<i32>,
    pub to_mails: Vec<String>,
    pub cc_mails: Option<Vec<String>>,
    pub bcc_mails: Option<Vec<String>>,
    pub account_id: JsonLong,
    pub from_mail: String,
    pub template_id: JsonLong,
    pub template_code: String,
    pub template_nickname: Option<String>,
    pub template_title: String,
    pub template_content: String,
    #[schema(value_type = Object)]
    pub template_params: serde_json::Value,
    pub send_status: i32,
    pub send_time: Option<JsonDateTime>,
    pub send_message_id: Option<String>,
    pub send_exception: Option<String>,
    pub create_time: JsonDateTime,
}

/// Java `StringListTypeHandler#getResult`：`StrUtil.splitTrim(value, ",")`，去掉空白项。
fn split_mails(value: &str) -> Vec<String> {
    value
        .split(',')
        .map(str::trim)
        .filter(|mail| !mail.is_empty())
        .map(str::to_string)
        .collect()
}

impl From<mail_log::Model> for MailLogRespVo {
    fn from(m: mail_log::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            user_id: m.user_id.map(JsonLong),
            user_type: m.user_type.map(Into::into),
            to_mails: split_mails(&m.to_mails),
            cc_mails: m.cc_mails.as_deref().map(split_mails),
            bcc_mails: m.bcc_mails.as_deref().map(split_mails),
            account_id: JsonLong(m.account_id),
            from_mail: m.from_mail,
            template_id: JsonLong(m.template_id),
            template_code: m.template_code,
            template_nickname: m.template_nickname,
            template_title: m.template_title,
            template_content: m.template_content,
            template_params: serde_json::from_str(&m.template_params)
                .unwrap_or(serde_json::Value::Null),
            send_status: m.send_status.into(),
            send_time: m.send_time.map(JsonDateTime),
            send_message_id: m.send_message_id,
            send_exception: m.send_exception,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

pub(super) struct LogPageQuery {
    pub user_id: Option<i64>,
    pub user_type: Option<i32>,
    pub to_mail: Option<String>,
    pub account_id: Option<i64>,
    pub template_id: Option<i64>,
    pub send_status: Option<i32>,
    pub send_time: [Option<NaiveDateTime>; 2],
}
