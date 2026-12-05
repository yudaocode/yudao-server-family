//! 短信客户端，对应 Java `framework/sms/core/client/impl/*`（阿里云、腾讯云、华为云、七牛云、钉钉调试）。
//!
//! 签名逐步对照 Java 源码；时间、随机数由调用方传入的 [`SignClock`] 提供，单测用固定值与 Java 转写
//! 的结果比对（`output/probes/sms/SmsSignProbe.java`）。
//!
//! HTTP 层：
//! - 与 Java 一样不看响应状态码，按响应体 JSON 解析；
//! - 连接 10 秒、整体 30 秒超时（Hutool 默认不限时）；不跟随重定向（签名请求不转发到别的地址）；
//! - `Host` 等请求头与 Java 一样显式设置并参与签名；
//! - [`SmsHttp::with_base_override`] 把所有请求改发到指定基地址（保留路径与查询串、保留原 `Host` 头），
//!   只给集成测试的本地 HTTP 服务使用，server 的环境变量不提供这个配置。

use std::fmt;
use std::time::Duration;

use base64::Engine;
use base64::engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD};
use chrono::{DateTime, NaiveDateTime, Utc};
use hmac::{Hmac, KeyInit, Mac};
use serde::Serialize;
use serde::ser::SerializeMap;
use serde_json::Value;
use sha1::Sha1;
use sha2::{Digest, Sha256};

use crate::entity::sms_channel;

/// Java `SmsChannelEnum`。
pub(crate) mod channel_code {
    pub(crate) const DEBUG_DING_TALK: &str = "DEBUG_DING_TALK";
    pub(crate) const ALIYUN: &str = "ALIYUN";
    pub(crate) const TENCENT: &str = "TENCENT";
    pub(crate) const HUAWEI: &str = "HUAWEI";
    pub(crate) const QINIU: &str = "QINIU";
}

/// Java `SmsTemplateAuditStatusEnum`。
pub(crate) mod audit_status {
    pub(crate) const CHECKING: i32 = 1;
    pub(crate) const SUCCESS: i32 = 2;
    pub(crate) const FAIL: i32 = 3;
}

/// 客户端失败原因（Java 的异常，由调用方转成 `SMS_TEMPLATE_API_ERROR` 或写入发送日志）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct ClientError(pub String);

impl fmt::Display for ClientError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ClientError {}

fn fail<T>(message: impl Into<String>) -> Result<T, ClientError> {
    Err(ClientError(message.into()))
}

/// Java `SmsChannelProperties`。含密钥，手写 `Debug`。
#[derive(Clone)]
pub(crate) struct SmsChannelProperties {
    pub id: i64,
    pub signature: String,
    pub code: String,
    pub api_key: String,
    pub api_secret: Option<String>,
    pub callback_url: Option<String>,
}

impl fmt::Debug for SmsChannelProperties {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("SmsChannelProperties")
            .field("id", &self.id)
            .field("code", &self.code)
            .finish_non_exhaustive()
    }
}

impl From<&sms_channel::Model> for SmsChannelProperties {
    fn from(channel: &sms_channel::Model) -> Self {
        Self {
            id: channel.id,
            signature: channel.signature.clone(),
            code: channel.code.clone(),
            api_key: channel.api_key.clone(),
            api_secret: channel.api_secret.clone(),
            callback_url: channel.callback_url.clone(),
        }
    }
}

/// Java `KeyValue<String, Object>`：按模板参数顺序排列。
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct SmsParam {
    pub key: String,
    pub value: Value,
}

/// Java `SmsSendRespDTO`。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub(crate) struct SmsSendResp {
    pub success: bool,
    pub api_request_id: Option<String>,
    pub serial_no: Option<String>,
    pub api_code: Option<String>,
    pub api_msg: Option<String>,
}

/// Java `SmsReceiveRespDTO`。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub(crate) struct SmsReceiveResp {
    pub success: bool,
    pub error_code: Option<String>,
    pub error_msg: Option<String>,
    pub mobile: Option<String>,
    pub receive_time: Option<NaiveDateTime>,
    pub serial_no: Option<String>,
    pub log_id: Option<i64>,
}

/// Java `SmsTemplateRespDTO`。
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct SmsTemplateResp {
    pub id: Option<String>,
    pub content: Option<String>,
    pub audit_status: i32,
    pub audit_reason: Option<String>,
}

/// 签名用的时间与随机数。
pub(crate) struct SignClock {
    pub now: DateTime<Utc>,
    pub nonce: String,
}

impl SignClock {
    fn current() -> Self {
        Self {
            now: Utc::now(),
            nonce: uuid::Uuid::new_v4().to_string(),
        }
    }
}

// ========== HTTP ==========

const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(30);

/// 各通道共用的 HTTP 客户端。
#[derive(Clone)]
pub(crate) struct SmsHttp {
    client: reqwest::Client,
    base_override: Option<String>,
}

impl SmsHttp {
    pub(crate) fn new() -> Result<Self, reqwest::Error> {
        let client = reqwest::Client::builder()
            .connect_timeout(CONNECT_TIMEOUT)
            .timeout(REQUEST_TIMEOUT)
            .redirect(reqwest::redirect::Policy::none())
            .build()?;
        Ok(Self {
            client,
            base_override: None,
        })
    }

    /// 测试用：所有请求改发到 `base`（如 `http://127.0.0.1:8080`），路径、查询串与请求头不变。
    pub(crate) fn with_base_override(mut self, base: Option<String>) -> Self {
        self.base_override = base.map(|base| base.trim_end_matches('/').to_string());
        self
    }

    fn url(&self, origin: &str, path_and_query: &str) -> String {
        match &self.base_override {
            Some(base) => format!("{base}{path_and_query}"),
            None => format!("{origin}{path_and_query}"),
        }
    }

    async fn execute(
        &self,
        method: reqwest::Method,
        url: &str,
        headers: &[(&str, String)],
        body: Option<String>,
    ) -> Result<String, ClientError> {
        let mut request = self.client.request(method, url);
        for (name, value) in headers {
            request = request.header(*name, value.as_str());
        }
        if let Some(body) = body {
            request = request.body(body);
        }
        let response = request.send().await.map_err(describe)?;
        response.text().await.map_err(describe)
    }
}

/// 错误链拼成一行。先去掉请求地址：钉钉的 `access_token`、腾讯等的查询参数都在 URL 里，
/// 这段文字会写进短信日志的 `api_send_msg` 和运行日志。
fn describe(error: reqwest::Error) -> ClientError {
    let error = error.without_url();
    let mut message = error.to_string();
    let mut source = std::error::Error::source(&error);
    while let Some(cause) = source {
        message.push_str(": ");
        message.push_str(&cause.to_string());
        source = cause.source();
    }
    ClientError(message)
}

// ========== 编码与摘要 ==========

fn sha256_hex(data: &str) -> String {
    hex::encode(Sha256::digest(data.as_bytes()))
}

fn hmac_sha256(key: &[u8], data: &str) -> Vec<u8> {
    let mut mac = <Hmac<Sha256> as KeyInit>::new_from_slice(key).expect("HMAC 接受任意长度的密钥");
    mac.update(data.as_bytes());
    mac.finalize().into_bytes().to_vec()
}

fn hmac_sha1(key: &[u8], data: &str) -> Vec<u8> {
    let mut mac = <Hmac<Sha1> as KeyInit>::new_from_slice(key).expect("HMAC 接受任意长度的密钥");
    mac.update(data.as_bytes());
    mac.finalize().into_bytes().to_vec()
}

/// Java `URLEncoder.encode(value, UTF_8)`（表单编码，空格为 `+`）。
fn java_url_encode(value: &str) -> String {
    form_urlencoded::byte_serialize(value.as_bytes()).collect()
}

/// 阿里云 `percentCode`：表单编码后 `+`→`%20`、`*`→`%2A`、`%7E`→`~`。
fn aliyun_percent(value: &str) -> String {
    java_url_encode(value)
        .replace('+', "%20")
        .replace('*', "%2A")
        .replace("%7E", "~")
}

/// Java `String.split(" ")`：去掉末尾的空串。
fn java_split_space(value: &str) -> Vec<&str> {
    let mut parts: Vec<&str> = value.split(' ').collect();
    while parts.last().is_some_and(|part| part.is_empty()) {
        parts.pop();
    }
    parts
}

/// Java `String.trim()`：去掉首尾 `<= ' '` 的字符。
fn java_trim(value: &str) -> &str {
    value.trim_matches(|c: char| c <= ' ')
}

/// Java `String.valueOf(Object)`（值来自 Jackson 反序列化的 `Map<String, Object>`）。
pub(crate) fn java_string(value: &Value) -> String {
    match value {
        Value::Null => "null".to_string(),
        Value::Bool(value) => value.to_string(),
        Value::Number(number) => number.to_string(),
        Value::String(text) => text.clone(),
        Value::Array(items) => {
            let items: Vec<String> = items.iter().map(java_string).collect();
            format!("[{}]", items.join(", "))
        }
        Value::Object(map) => {
            let items: Vec<String> = map
                .iter()
                .map(|(key, value)| format!("{key}={}", java_string(value)))
                .collect();
            format!("{{{}}}", items.join(", "))
        }
    }
}

/// 按参数顺序序列化为 JSON 对象（Java `LinkedHashMap`）：模板里重复的参数名只出现一次，
/// 位置取第一次出现处，值取最后一次（`put` 覆盖）。
struct OrderedParams<'a>(&'a [SmsParam]);

impl<'a> OrderedParams<'a> {
    /// Java `MapUtils.convertMap` 得到的 `LinkedHashMap` 的条目顺序与取值。
    fn entries(&self) -> Vec<(&'a str, &'a Value)> {
        let mut entries: Vec<(&str, &Value)> = Vec::with_capacity(self.0.len());
        for param in self.0 {
            match entries.iter_mut().find(|(key, _)| *key == param.key) {
                Some(entry) => entry.1 = &param.value,
                None => entries.push((&param.key, &param.value)),
            }
        }
        entries
    }
}

impl Serialize for OrderedParams<'_> {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let entries = self.entries();
        let mut map = serializer.serialize_map(Some(entries.len()))?;
        for (key, value) in entries {
            map.serialize_entry(key, value)?;
        }
        map.end()
    }
}

fn to_json<T: Serialize>(value: &T) -> Result<String, ClientError> {
    serde_json::to_string(value).map_err(|error| ClientError(error.to_string()))
}

// ========== 响应 JSON（Hutool JSONObject 的取值语义） ==========

/// 响应不是 JSON 对象时只记本地原因，不带响应原文（网关错误页可能回显请求参数）。
fn parse_object(text: &str) -> Result<serde_json::Map<String, Value>, ClientError> {
    match serde_json::from_str::<Value>(text) {
        Ok(Value::Object(map)) => Ok(map),
        Ok(_) => fail("响应不是 JSON 对象"),
        Err(_) => fail("响应不是合法的 JSON"),
    }
}

/// Hutool `getStr`：字符串原样，其它类型转文本，null 或缺失为 `None`。
fn json_str(object: &serde_json::Map<String, Value>, key: &str) -> Option<String> {
    match object.get(key)? {
        Value::Null => None,
        Value::String(text) => Some(text.clone()),
        other => Some(other.to_string()),
    }
}

/// Hutool `getLong` / `getInt`：数字或数字文本。
fn json_i64(object: &serde_json::Map<String, Value>, key: &str) -> Option<i64> {
    match object.get(key)? {
        Value::Number(number) => number
            .as_i64()
            .or_else(|| number.as_f64().map(|value| value as i64)),
        Value::String(text) => text.trim().parse().ok(),
        _ => None,
    }
}

/// Hutool `getBool`：布尔或 `true`/`false` 文本。
fn json_bool(object: &serde_json::Map<String, Value>, key: &str) -> Option<bool> {
    match object.get(key)? {
        Value::Bool(value) => Some(*value),
        Value::String(text) => match text.trim().to_ascii_lowercase().as_str() {
            "true" | "yes" | "1" => Some(true),
            "false" | "no" | "0" => Some(false),
            _ => None,
        },
        Value::Number(number) => number.as_i64().map(|value| value != 0),
        _ => None,
    }
}

fn json_first_object<'a>(
    object: &'a serde_json::Map<String, Value>,
    key: &str,
) -> Result<&'a serde_json::Map<String, Value>, ClientError> {
    object
        .get(key)
        .and_then(Value::as_array)
        .and_then(|items| items.first())
        .and_then(Value::as_object)
        .ok_or_else(|| ClientError(format!("响应缺少 {key}")))
}

/// Hutool `getLocalDateTime`：`yyyy-MM-dd HH:mm:ss` 等常见格式，解析失败为 `None`。
fn parse_local_date_time(text: &str) -> Option<NaiveDateTime> {
    let text = text.trim();
    [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S%.f",
    ]
    .iter()
    .find_map(|format| NaiveDateTime::parse_from_str(text, format).ok())
}

// ========== 客户端 ==========

enum Kind {
    Aliyun,
    Tencent {
        secret_id: String,
        sdk_app_id: String,
    },
    Huawei {
        access_key: String,
        sender: String,
    },
    Qiniu,
    DingTalk,
}

/// 按渠道编码创建的短信客户端（Java `SmsClientFactoryImpl#createSmsClient`）。
pub(crate) struct SmsClient {
    properties: SmsChannelProperties,
    kind: Kind,
    http: SmsHttp,
}

fn require(value: Option<&str>, message: &str) -> Result<String, ClientError> {
    match value {
        Some(value) if !value.is_empty() => Ok(value.to_string()),
        _ => fail(message),
    }
}

/// `apiKey` 由两段组成（腾讯云 `secretId sdkAppId`、华为云 `accessKeyId sender`）：校验 trim 后按单个空格
/// 正好两段，取值时按最后一个空格拆分原值（Java `StrUtil.subBefore/subAfter(.., true)`）。
fn split_combined_key(api_key: &str, message: &str) -> Result<(String, String), ClientError> {
    require(Some(api_key), "apiKey 不能为空")?;
    if java_split_space(java_trim(api_key)).len() != 2 {
        return fail(message);
    }
    let (before, after) = api_key.rsplit_once(' ').unwrap_or((api_key, ""));
    Ok((before.to_string(), after.to_string()))
}

impl SmsClient {
    /// 构造时的参数断言与 Java 各客户端的构造函数一致，失败返回断言文案。
    pub(crate) fn new(
        properties: SmsChannelProperties,
        http: SmsHttp,
    ) -> Result<Self, ClientError> {
        let secret = properties.api_secret.as_deref();
        let kind = match properties.code.as_str() {
            channel_code::ALIYUN => {
                require(Some(&properties.api_key), "apiKey 不能为空")?;
                require(secret, "apiSecret 不能为空")?;
                Kind::Aliyun
            }
            channel_code::TENCENT => {
                require(secret, "apiSecret 不能为空")?;
                let (secret_id, sdk_app_id) = split_combined_key(
                    &properties.api_key,
                    "腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]",
                )?;
                Kind::Tencent {
                    secret_id,
                    sdk_app_id,
                }
            }
            channel_code::HUAWEI => {
                require(Some(&properties.api_key), "apiKey 不能为空")?;
                require(secret, "apiSecret 不能为空")?;
                let (access_key, sender) = split_combined_key(
                    &properties.api_key,
                    "华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]",
                )?;
                Kind::Huawei { access_key, sender }
            }
            channel_code::QINIU => {
                require(Some(&properties.api_key), "apiKey 不能为空")?;
                require(secret, "apiSecret 不能为空")?;
                Kind::Qiniu
            }
            channel_code::DEBUG_DING_TALK => {
                require(Some(&properties.api_key), "apiKey 不能为空")?;
                require(secret, "apiSecret 不能为空")?;
                Kind::DingTalk
            }
            other => return fail(format!("渠道类型({other}) 不存在")),
        };
        Ok(Self {
            properties,
            kind,
            http,
        })
    }

    fn secret(&self) -> &str {
        self.properties.api_secret.as_deref().unwrap_or_default()
    }

    /// Java `SmsClient#sendSms`。
    pub(crate) async fn send_sms(
        &self,
        log_id: i64,
        mobile: &str,
        api_template_id: &str,
        params: &[SmsParam],
    ) -> Result<SmsSendResp, ClientError> {
        let clock = SignClock::current();
        match &self.kind {
            Kind::Aliyun => {
                self.aliyun_send(&clock, log_id, mobile, api_template_id, params)
                    .await
            }
            Kind::Tencent { .. } => {
                self.tencent_send(&clock, mobile, api_template_id, params)
                    .await
            }
            Kind::Huawei { .. } => {
                self.huawei_send(&clock, log_id, mobile, api_template_id, params)
                    .await
            }
            Kind::Qiniu => {
                self.qiniu_send(&clock, log_id, mobile, api_template_id, params)
                    .await
            }
            Kind::DingTalk => self.ding_talk_send(&clock, log_id, mobile, params).await,
        }
    }

    /// Java `SmsClient#getSmsTemplate`：`Ok(None)` 表示查不到（阿里云响应码不是 `OK`）。
    pub(crate) async fn get_sms_template(
        &self,
        api_template_id: &str,
    ) -> Result<Option<SmsTemplateResp>, ClientError> {
        let clock = SignClock::current();
        match &self.kind {
            Kind::Aliyun => self.aliyun_template(&clock, api_template_id).await,
            Kind::Tencent { .. } => self.tencent_template(&clock, api_template_id).await,
            Kind::Huawei { .. } => {
                // 华为模板查询与发送是两套密钥，Java 不请求远程，只校验格式
                if java_split_space(api_template_id).len() != 2 {
                    return fail("格式不正确，需要满足：apiTemplateId sender");
                }
                Ok(Some(SmsTemplateResp {
                    id: Some(api_template_id.to_string()),
                    content: None,
                    audit_status: audit_status::SUCCESS,
                    audit_reason: None,
                }))
            }
            Kind::Qiniu => self.qiniu_template(&clock, api_template_id).await,
            Kind::DingTalk => Ok(Some(SmsTemplateResp {
                id: Some(api_template_id.to_string()),
                content: Some(String::new()),
                audit_status: audit_status::SUCCESS,
                audit_reason: Some(String::new()),
            })),
        }
    }

    // ---------- 阿里云 ----------

    async fn aliyun_send(
        &self,
        clock: &SignClock,
        log_id: i64,
        mobile: &str,
        api_template_id: &str,
        params: &[SmsParam],
    ) -> Result<SmsSendResp, ClientError> {
        if self.properties.signature.trim().is_empty() {
            return fail("短信签名不能为空");
        }
        let query = vec![
            ("OutId", log_id.to_string()),
            ("PhoneNumbers", mobile.to_string()),
            ("SignName", self.properties.signature.clone()),
            ("TemplateCode", api_template_id.to_string()),
            ("TemplateParam", to_json(&OrderedParams(params))?),
        ];
        let response = self.aliyun_request(clock, "SendSms", query).await?;
        let code = json_str(&response, "Code");
        Ok(SmsSendResp {
            success: code.as_deref() == Some(ALIYUN_CODE_SUCCESS),
            serial_no: json_str(&response, "BizId"),
            api_request_id: json_str(&response, "RequestId"),
            api_code: code,
            api_msg: json_str(&response, "Message"),
        })
    }

    async fn aliyun_template(
        &self,
        clock: &SignClock,
        api_template_id: &str,
    ) -> Result<Option<SmsTemplateResp>, ClientError> {
        let query = vec![("TemplateCode", api_template_id.to_string())];
        let response = self.aliyun_request(clock, "GetSmsTemplate", query).await?;
        if json_str(&response, "Code").as_deref() != Some(ALIYUN_CODE_SUCCESS) {
            tracing::error!(
                api_template_id,
                code = ?json_str(&response, "Code"),
                message = ?json_str(&response, "Message"),
                "[getSmsTemplate] 阿里云响应不正确"
            );
            return Ok(None);
        }
        let status = json_i64(&response, "TemplateStatus");
        let audit_status = match status {
            Some(0) => audit_status::CHECKING,
            Some(1) => audit_status::SUCCESS,
            Some(2) => audit_status::FAIL,
            other => return fail(unknown_audit_status(other)),
        };
        Ok(Some(SmsTemplateResp {
            id: json_str(&response, "TemplateCode"),
            content: json_str(&response, "TemplateContent"),
            audit_status,
            audit_reason: json_str(&response, "Reason"),
        }))
    }

    async fn aliyun_request(
        &self,
        clock: &SignClock,
        api_name: &str,
        query: Vec<(&str, String)>,
    ) -> Result<serde_json::Map<String, Value>, ClientError> {
        let signed = aliyun_sign(
            &self.properties.api_key,
            self.secret(),
            api_name,
            query,
            clock,
        );
        let url = self
            .http
            .url(ALIYUN_ORIGIN, &format!("/?{}", signed.query_string));
        let body = self
            .http
            .execute(
                reqwest::Method::POST,
                &url,
                &signed.headers(),
                Some(String::new()),
            )
            .await?;
        parse_object(&body)
    }

    // ---------- 腾讯云 ----------

    async fn tencent_send(
        &self,
        clock: &SignClock,
        mobile: &str,
        api_template_id: &str,
        params: &[SmsParam],
    ) -> Result<SmsSendResp, ClientError> {
        let Kind::Tencent { sdk_app_id, .. } = &self.kind else {
            unreachable!("仅腾讯云调用");
        };
        let body = TencentSendBody {
            phone_number_set: [mobile],
            sign_name: &self.properties.signature,
            sms_sdk_app_id: sdk_app_id,
            template_id: api_template_id,
            template_param_set: params
                .iter()
                .map(|param| java_string(&param.value))
                .collect(),
        };
        let response = self
            .tencent_request(clock, "SendSms", to_json(&body)?)
            .await?;
        let result = response
            .get("Response")
            .and_then(Value::as_object)
            .ok_or_else(|| ClientError("响应缺少 Response".into()))?;
        let request_id = json_str(result, "RequestId");
        if let Some(error) = result.get("Error").and_then(Value::as_object) {
            return Ok(SmsSendResp {
                success: false,
                api_request_id: request_id,
                api_code: json_str(error, "Code"),
                api_msg: json_str(error, "Message"),
                serial_no: None,
            });
        }
        let status = json_first_object(result, "SendStatusSet")?;
        Ok(SmsSendResp {
            success: json_str(status, "Code").as_deref() == Some(TENCENT_CODE_SUCCESS),
            api_request_id: request_id,
            serial_no: json_str(status, "SerialNo"),
            api_code: None,
            api_msg: json_str(status, "Message"),
        })
    }

    async fn tencent_template(
        &self,
        clock: &SignClock,
        api_template_id: &str,
    ) -> Result<Option<SmsTemplateResp>, ClientError> {
        let template_id: i32 = api_template_id
            .parse()
            .map_err(|_| ClientError(format!("For input string: \"{api_template_id}\"")))?;
        let body = TencentTemplateBody {
            international: 0,
            template_id_set: [template_id],
        };
        let response = self
            .tencent_request(clock, "DescribeSmsTemplateList", to_json(&body)?)
            .await?;
        let result = response
            .get("Response")
            .and_then(Value::as_object)
            .ok_or_else(|| ClientError("响应缺少 Response".into()))?;
        if let Some(error) = result.get("Error").and_then(Value::as_object) {
            return fail(format!(
                "{}: {}",
                json_str(error, "Code").unwrap_or_default(),
                json_str(error, "Message").unwrap_or_default()
            ));
        }
        let status = json_first_object(result, "DescribeTemplateStatusSet")?;
        let audit_status = match json_i64(status, "StatusCode") {
            Some(1) => audit_status::CHECKING,
            Some(0) => audit_status::SUCCESS,
            Some(-1) => audit_status::FAIL,
            other => return fail(unknown_audit_status(other)),
        };
        let required =
            |key: &str| json_str(status, key).ok_or_else(|| ClientError(format!("响应缺少 {key}")));
        Ok(Some(SmsTemplateResp {
            id: Some(api_template_id.to_string()),
            content: Some(required("TemplateContent")?),
            audit_status,
            audit_reason: Some(required("ReviewReply")?),
        }))
    }

    async fn tencent_request(
        &self,
        clock: &SignClock,
        action: &str,
        payload: String,
    ) -> Result<serde_json::Map<String, Value>, ClientError> {
        let Kind::Tencent { secret_id, .. } = &self.kind else {
            unreachable!("仅腾讯云调用");
        };
        let headers = tencent_sign(secret_id, self.secret(), action, &payload, clock);
        let url = self.http.url(TENCENT_ORIGIN, "/");
        let body = self
            .http
            .execute(reqwest::Method::POST, &url, &headers, Some(payload))
            .await?;
        parse_object(&body)
    }

    // ---------- 华为云 ----------

    async fn huawei_send(
        &self,
        clock: &SignClock,
        log_id: i64,
        mobile: &str,
        api_template_id: &str,
        params: &[SmsParam],
    ) -> Result<SmsSendResp, ClientError> {
        let Kind::Huawei { access_key, sender } = &self.kind else {
            unreachable!("仅华为云调用");
        };
        let values: Vec<String> = params
            .iter()
            .map(|param| java_string(&param.value))
            .collect();
        let body = huawei_body(
            sender,
            mobile,
            api_template_id,
            &to_json(&values)?,
            self.properties.callback_url.as_deref(),
            log_id,
        );
        let headers = huawei_sign(access_key, self.secret(), &body, clock);
        let url = self.http.url(HUAWEI_ORIGIN, HUAWEI_PATH);
        let text = self
            .http
            .execute(reqwest::Method::POST, &url, &headers, Some(body))
            .await?;
        let response = parse_object(&text)?;
        if !response.contains_key("result") {
            // 例如密钥不正确
            return Ok(SmsSendResp {
                success: false,
                api_code: json_str(&response, "code"),
                api_msg: json_str(&response, "description"),
                ..SmsSendResp::default()
            });
        }
        let result = json_first_object(&response, "result")?;
        Ok(SmsSendResp {
            success: json_str(&response, "code").as_deref() == Some(HUAWEI_CODE_SUCCESS),
            serial_no: json_str(result, "smsMsgId"),
            api_code: json_str(result, "status"),
            ..SmsSendResp::default()
        })
    }

    // ---------- 七牛云 ----------

    async fn qiniu_send(
        &self,
        clock: &SignClock,
        log_id: i64,
        mobile: &str,
        api_template_id: &str,
        params: &[SmsParam],
    ) -> Result<SmsSendResp, ClientError> {
        let body = to_json(&QiniuSendBody {
            template_id: api_template_id,
            mobile,
            parameters: OrderedParams(params),
            seq: log_id.to_string(),
        })?;
        let response = self
            .qiniu_request(clock, reqwest::Method::POST, QINIU_SEND_PATH, Some(body))
            .await?;
        if json_str(&response, "error").is_some_and(|error| !error.is_empty()) {
            return Ok(SmsSendResp {
                success: false,
                api_code: json_str(&response, "error"),
                api_request_id: json_str(&response, "request_id"),
                api_msg: json_str(&response, "message"),
                serial_no: None,
            });
        }
        Ok(SmsSendResp {
            success: response.contains_key("message_id"),
            serial_no: json_str(&response, "message_id"),
            ..SmsSendResp::default()
        })
    }

    async fn qiniu_template(
        &self,
        clock: &SignClock,
        api_template_id: &str,
    ) -> Result<Option<SmsTemplateResp>, ClientError> {
        // 模板编号作为路径的一段，按段编码，不能借 `/`、`?` 改变请求的接口
        let path = format!("/v1/template/{}", aliyun_percent(api_template_id));
        let response = self
            .qiniu_request(clock, reqwest::Method::GET, &path, None)
            .await?;
        if let Some(error) = json_str(&response, "error").filter(|error| !error.is_empty()) {
            return fail(format!(
                "{error}: {}",
                json_str(&response, "message").unwrap_or_default()
            ));
        }
        let audit_status = match json_str(&response, "audit_status").as_deref() {
            Some("passed") => audit_status::SUCCESS,
            Some("reviewing") => audit_status::CHECKING,
            Some("rejected") => audit_status::FAIL,
            other => return fail(format!("未知审核状态({})", other.unwrap_or("null"))),
        };
        Ok(Some(SmsTemplateResp {
            id: json_str(&response, "id"),
            content: json_str(&response, "template"),
            audit_status,
            audit_reason: json_str(&response, "reject_reason"),
        }))
    }

    async fn qiniu_request(
        &self,
        clock: &SignClock,
        method: reqwest::Method,
        path: &str,
        body: Option<String>,
    ) -> Result<serde_json::Map<String, Value>, ClientError> {
        let headers = qiniu_sign(
            &self.properties.api_key,
            self.secret(),
            method.as_str(),
            path,
            body.as_deref().unwrap_or_default(),
            clock,
        );
        let url = self.http.url(QINIU_ORIGIN, path);
        let text = self.http.execute(method, &url, &headers, body).await?;
        parse_object(&text)
    }

    // ---------- 钉钉（调试） ----------

    async fn ding_talk_send(
        &self,
        clock: &SignClock,
        log_id: i64,
        mobile: &str,
        params: &[SmsParam],
    ) -> Result<SmsSendResp, ClientError> {
        let timestamp = clock.now.timestamp_millis();
        let sign = ding_talk_sign(self.secret(), timestamp);
        let path = format!(
            "/robot/send?access_token={}&timestamp={timestamp}&sign={}",
            java_url_encode(&self.properties.api_key),
            java_url_encode(&sign)
        );
        let url = self.http.url(DING_TALK_ORIGIN, &path);
        let body = serde_json::json!({
            "msgtype": "text",
            "text": { "content": ding_talk_content(mobile, log_id, params) },
        })
        .to_string();
        let headers = [("Content-Type", "application/json;charset=UTF-8".to_string())];
        let text = self
            .http
            .execute(reqwest::Method::POST, &url, &headers, Some(body))
            .await?;
        let response = parse_object(&text)?;
        let error_code = json_str(&response, "errcode");
        Ok(SmsSendResp {
            success: error_code.as_deref() == Some("0"),
            serial_no: Some(uuid::Uuid::new_v4().to_string()),
            api_code: error_code,
            api_msg: json_str(&response, "errmsg"),
            api_request_id: None,
        })
    }
}

fn unknown_audit_status(status: Option<i64>) -> String {
    match status {
        Some(status) => format!("未知审核状态({status})"),
        None => "未知审核状态(null)".to_string(),
    }
}

// ========== 各通道签名（纯函数，单测与 Java 转写结果比对） ==========

const ALIYUN_ORIGIN: &str = "https://dysmsapi.aliyuncs.com";
const ALIYUN_HOST: &str = "dysmsapi.aliyuncs.com";
const ALIYUN_VERSION: &str = "2017-05-25";
const ALIYUN_CODE_SUCCESS: &str = "OK";

struct AliyunSigned {
    query_string: String,
    /// 按名称排序的 `host`、`x-acs-*` 头
    signed_headers: Vec<(&'static str, String)>,
    authorization: String,
}

impl AliyunSigned {
    fn headers(&self) -> Vec<(&str, String)> {
        let mut headers: Vec<(&str, String)> = self
            .signed_headers
            .iter()
            .map(|(name, value)| (*name, value.clone()))
            .collect();
        headers.push(("Authorization", self.authorization.clone()));
        headers
    }
}

/// Java `AliyunSmsClient#request`（ACS3-HMAC-SHA256）。`query` 按键排序（`TreeMap`）。
fn aliyun_sign(
    api_key: &str,
    api_secret: &str,
    api_name: &str,
    mut query: Vec<(&str, String)>,
    clock: &SignClock,
) -> AliyunSigned {
    query.sort_by(|a, b| a.0.cmp(b.0));
    let query_string = query
        .iter()
        .map(|(key, value)| format!("{}={}", aliyun_percent(key), aliyun_percent(value)))
        .collect::<Vec<_>>()
        .join("&");
    let hashed_payload = sha256_hex("");
    let signed_headers = vec![
        ("host", ALIYUN_HOST.to_string()),
        ("x-acs-action", api_name.to_string()),
        ("x-acs-content-sha256", hashed_payload.clone()),
        (
            "x-acs-date",
            clock.now.format("%Y-%m-%dT%H:%M:%SZ").to_string(),
        ),
        ("x-acs-signature-nonce", clock.nonce.clone()),
        ("x-acs-version", ALIYUN_VERSION.to_string()),
    ];
    let canonical_headers: String = signed_headers
        .iter()
        .map(|(name, value)| format!("{name}:{}\n", value.trim()))
        .collect();
    let signed_names = signed_headers
        .iter()
        .map(|(name, _)| *name)
        .collect::<Vec<_>>()
        .join(";");
    let canonical_request =
        format!("POST\n/\n{query_string}\n{canonical_headers}\n{signed_names}\n{hashed_payload}");
    let string_to_sign = format!("ACS3-HMAC-SHA256\n{}", sha256_hex(&canonical_request));
    let signature = hex::encode(hmac_sha256(api_secret.as_bytes(), &string_to_sign));
    AliyunSigned {
        query_string,
        signed_headers,
        authorization: format!(
            "ACS3-HMAC-SHA256 Credential={api_key}, SignedHeaders={signed_names}, Signature={signature}"
        ),
    }
}

const TENCENT_ORIGIN: &str = "https://sms.tencentcloudapi.com";
const TENCENT_HOST: &str = "sms.tencentcloudapi.com";
const TENCENT_VERSION: &str = "2021-01-11";
const TENCENT_REGION: &str = "ap-guangzhou";
const TENCENT_CODE_SUCCESS: &str = "Ok";

/// 腾讯云 `SendSms` 请求体，字段按键排序（Java `TreeMap`）。
#[derive(Serialize)]
struct TencentSendBody<'a> {
    #[serde(rename = "PhoneNumberSet")]
    phone_number_set: [&'a str; 1],
    #[serde(rename = "SignName")]
    sign_name: &'a str,
    #[serde(rename = "SmsSdkAppId")]
    sms_sdk_app_id: &'a str,
    #[serde(rename = "TemplateId")]
    template_id: &'a str,
    #[serde(rename = "TemplateParamSet")]
    template_param_set: Vec<String>,
}

#[derive(Serialize)]
struct TencentTemplateBody {
    #[serde(rename = "International")]
    international: i64,
    #[serde(rename = "TemplateIdSet")]
    template_id_set: [i32; 1],
}

/// Java `TencentSmsClient#request`（TC3-HMAC-SHA256），返回全部请求头。
fn tencent_sign(
    secret_id: &str,
    secret_key: &str,
    action: &str,
    payload: &str,
    clock: &SignClock,
) -> Vec<(&'static str, String)> {
    let timestamp = clock.now.timestamp();
    let date = clock.now.format("%Y-%m-%d").to_string();
    let canonical_headers = format!(
        "content-type:application/json; charset=utf-8\nhost:{TENCENT_HOST}\nx-tc-action:{}\n",
        action.to_lowercase()
    );
    let signed_headers = "content-type;host;x-tc-action";
    let canonical_request = format!(
        "POST\n/\n\n{canonical_headers}\n{signed_headers}\n{}",
        sha256_hex(payload)
    );
    let credential_scope = format!("{date}/sms/tc3_request");
    let string_to_sign = format!(
        "TC3-HMAC-SHA256\n{timestamp}\n{credential_scope}\n{}",
        sha256_hex(&canonical_request)
    );
    let secret_date = hmac_sha256(format!("TC3{secret_key}").as_bytes(), &date);
    let secret_service = hmac_sha256(&secret_date, "sms");
    let secret_signing = hmac_sha256(&secret_service, "tc3_request");
    let signature = hex::encode(hmac_sha256(&secret_signing, &string_to_sign));
    vec![
        (
            "Content-Type",
            "application/json; charset=utf-8".to_string(),
        ),
        ("Host", TENCENT_HOST.to_string()),
        ("X-TC-Action", action.to_string()),
        ("X-TC-Timestamp", timestamp.to_string()),
        ("X-TC-Version", TENCENT_VERSION.to_string()),
        ("X-TC-Region", TENCENT_REGION.to_string()),
        (
            "Authorization",
            format!(
                "TC3-HMAC-SHA256 Credential={secret_id}/{credential_scope}, SignedHeaders={signed_headers}, Signature={signature}"
            ),
        ),
    ]
}

const HUAWEI_ORIGIN: &str = "https://smsapi.cn-north-4.myhuaweicloud.com:443";
const HUAWEI_HOST: &str = "smsapi.cn-north-4.myhuaweicloud.com:443";
const HUAWEI_PATH: &str = "/sms/batchSendSms/v1";
const HUAWEI_CODE_SUCCESS: &str = "000000";

/// Java `HuaweiSmsClient#sendSms` 的表单：固定顺序，值为空的项整段跳过（含前面的 `&`）。
fn huawei_body(
    sender: &str,
    mobile: &str,
    api_template_id: &str,
    template_paras: &str,
    callback_url: Option<&str>,
    log_id: i64,
) -> String {
    let log_id = log_id.to_string();
    let mut body = String::new();
    for (key, value) in [
        ("from=", Some(sender)),
        ("&to=", Some(mobile)),
        ("&templateId=", Some(api_template_id)),
        ("&templateParas=", Some(template_paras)),
        ("&statusCallback=", callback_url),
        ("&extend=", Some(log_id.as_str())),
    ] {
        if let Some(value) = value.filter(|value| !value.is_empty()) {
            body.push_str(key);
            body.push_str(&java_url_encode(value));
        }
    }
    body
}

/// Java `HuaweiSmsClient#request`（SDK-HMAC-SHA256）。签名用的 URI 末尾带 `/`，实际请求不带（Java 现状）。
fn huawei_sign(
    access_key: &str,
    secret: &str,
    body: &str,
    clock: &SignClock,
) -> Vec<(&'static str, String)> {
    let sdk_date = clock.now.format("%Y%m%dT%H%M%SZ").to_string();
    let signed_headers = "content-type;host;x-sdk-date";
    let canonical_request = format!(
        "POST\n{HUAWEI_PATH}/\n\ncontent-type:application/x-www-form-urlencoded\nhost:{HUAWEI_HOST}\nx-sdk-date:{sdk_date}\n\n{signed_headers}\n{}",
        sha256_hex(body)
    );
    let string_to_sign = format!(
        "SDK-HMAC-SHA256\n{sdk_date}\n{}",
        sha256_hex(&canonical_request)
    );
    let signature = hex::encode(hmac_sha256(secret.as_bytes(), &string_to_sign));
    vec![
        (
            "Content-Type",
            "application/x-www-form-urlencoded".to_string(),
        ),
        ("X-Sdk-Date", sdk_date),
        ("host", HUAWEI_HOST.to_string()),
        (
            "Authorization",
            format!(
                "SDK-HMAC-SHA256 Access={access_key}, SignedHeaders={signed_headers}, Signature={signature}"
            ),
        ),
    ]
}

const QINIU_ORIGIN: &str = "https://sms.qiniuapi.com";
const QINIU_HOST: &str = "sms.qiniuapi.com";
const QINIU_SEND_PATH: &str = "/v1/message/single";

/// 七牛 `POST /v1/message/single` 的请求体（Java `LinkedHashMap` 顺序）。
#[derive(Serialize)]
struct QiniuSendBody<'a> {
    template_id: &'a str,
    mobile: &'a str,
    parameters: OrderedParams<'a>,
    seq: String,
}

/// Java `QiniuSmsClient#request` + `getSignature`（HMAC-SHA1，URL 安全 Base64，无填充）。
fn qiniu_sign(
    access_key: &str,
    secret: &str,
    method: &str,
    path: &str,
    body: &str,
    clock: &SignClock,
) -> Vec<(&'static str, String)> {
    let sign_date = clock.now.format("%Y%m%dT%H%M%SZ").to_string();
    let data = format!(
        "{} {path}\nHost: {QINIU_HOST}\nContent-Type: application/json\nX-Qiniu-Date: {sign_date}\n\n{body}",
        method.to_uppercase()
    );
    let signature = URL_SAFE_NO_PAD.encode(hmac_sha1(secret.as_bytes(), &data));
    vec![
        ("HOST", QINIU_HOST.to_string()),
        ("Authorization", format!("Qiniu {access_key}:{signature}")),
        ("Content-Type", "application/json".to_string()),
        ("X-Qiniu-Date", sign_date),
    ]
}

const DING_TALK_ORIGIN: &str = "https://oapi.dingtalk.com";

/// 钉钉机器人加签：`Base64(HmacSHA256(secret, timestamp + "\n" + secret))`，标准字母表带填充。
fn ding_talk_sign(secret: &str, timestamp_millis: i64) -> String {
    STANDARD.encode(hmac_sha256(
        secret.as_bytes(),
        &format!("{timestamp_millis}\n{secret}"),
    ))
}

/// Java `String.format("【模拟短信】\n手机号：%s\n短信日志编号：%d\n模板参数：%s", ..)`，参数为
/// `MapUtils.convertMap` 得到的 `LinkedHashMap#toString`（重复参数名只出现一次，同 [`OrderedParams`]）。
fn ding_talk_content(mobile: &str, log_id: i64, params: &[SmsParam]) -> String {
    let params: Vec<String> = OrderedParams(params)
        .entries()
        .into_iter()
        .map(|(key, value)| format!("{key}={}", java_string(value)))
        .collect();
    format!(
        "【模拟短信】\n手机号：{mobile}\n短信日志编号：{log_id}\n模板参数：{{{}}}",
        params.join(", ")
    )
}

// ========== 回调解析（Java 各客户端的 parseSmsReceiveStatus） ==========

/// 按渠道编码解析回调报文。不需要渠道密钥（Java 用启动时创建的占位客户端）。
pub(crate) fn parse_receive_status(
    channel: &str,
    text: &str,
) -> Result<Vec<SmsReceiveResp>, ClientError> {
    match channel {
        channel_code::ALIYUN => parse_json_items(text)?
            .iter()
            .map(|item| {
                Ok(SmsReceiveResp {
                    success: json_bool(item, "success").unwrap_or(false),
                    error_code: json_str(item, "err_code"),
                    error_msg: json_str(item, "err_msg"),
                    mobile: json_str(item, "phone_number"),
                    receive_time: json_str(item, "report_time")
                        .as_deref()
                        .and_then(parse_local_date_time),
                    serial_no: json_str(item, "biz_id"),
                    log_id: json_i64(item, "out_id"),
                })
            })
            .collect(),
        channel_code::TENCENT => parse_json_items(text)?
            .iter()
            .map(|item| {
                Ok(SmsReceiveResp {
                    success: json_str(item, "report_status").as_deref() == Some("SUCCESS"),
                    error_code: json_str(item, "errmsg"),
                    error_msg: json_str(item, "description"),
                    mobile: json_str(item, "mobile"),
                    receive_time: json_str(item, "user_receive_time")
                        .as_deref()
                        .and_then(parse_local_date_time),
                    serial_no: json_str(item, "sid"),
                    log_id: None,
                })
            })
            .collect(),
        channel_code::HUAWEI => {
            let params: std::collections::HashMap<String, String> =
                form_urlencoded::parse(text.as_bytes())
                    .into_owned()
                    .collect();
            let status = params.get("status").cloned();
            let update_time = params
                .get("updateTime")
                .ok_or_else(|| ClientError("回调缺少 updateTime".into()))?;
            let receive_time = DateTime::parse_from_rfc3339(update_time)
                .map_err(|error| ClientError(format!("updateTime 格式不正确：{error}")))?
                .naive_utc();
            let log_id = params
                .get("extend")
                .and_then(|extend| extend.parse::<i64>().ok())
                .ok_or_else(|| ClientError("回调的 extend 不是日志编号".into()))?;
            Ok(vec![SmsReceiveResp {
                success: status.as_deref() == Some("DELIVRD"),
                error_code: status,
                error_msg: params.get("statusDesc").cloned(),
                mobile: params.get("to").cloned(),
                receive_time: Some(receive_time),
                serial_no: params.get("smsMsgId").cloned(),
                log_id: Some(log_id),
            }])
        }
        channel_code::QINIU => {
            let object = parse_object(text)?;
            let items = object
                .get("items")
                .and_then(Value::as_array)
                .ok_or_else(|| ClientError("回调缺少 items".into()))?;
            items
                .iter()
                .map(|item| {
                    let item = item
                        .as_object()
                        .ok_or_else(|| ClientError("items 的元素不是 JSON 对象".into()))?;
                    let status = json_str(item, "status");
                    Ok(SmsReceiveResp {
                        success: status.as_deref() == Some("DELIVRD"),
                        error_code: None,
                        error_msg: status,
                        mobile: json_str(item, "mobile"),
                        receive_time: json_i64(item, "delivrd_at").and_then(|seconds| {
                            yudao_framework::time::from_epoch_millis(seconds.saturating_mul(1000))
                        }),
                        serial_no: json_str(item, "message_id"),
                        log_id: json_i64(item, "seq"),
                    })
                })
                .collect()
        }
        channel_code::DEBUG_DING_TALK => fail("模拟短信客户端，暂时无需解析回调"),
        other => fail(format!("渠道类型({other}) 不存在")),
    }
}

fn parse_json_items(text: &str) -> Result<Vec<serde_json::Map<String, Value>>, ClientError> {
    let items = match serde_json::from_str::<Value>(text) {
        Ok(Value::Array(items)) => items,
        Ok(_) => return fail("回调报文不是 JSON 数组"),
        Err(error) => return fail(format!("回调报文不是合法的 JSON：{error}")),
    };
    items
        .into_iter()
        .map(|item| match item {
            Value::Object(object) => Ok(object),
            _ => fail("回调报文的元素不是 JSON 对象"),
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 期望值来自 `output/probes/sms/SmsSignProbe.java`（按 Java 源码转写、固定时间与随机数）。
    fn clock(rfc3339: &str) -> SignClock {
        SignClock {
            now: DateTime::parse_from_rfc3339(rfc3339)
                .unwrap()
                .with_timezone(&Utc),
            nonce: "0f8fad5b-d9cb-469f-a165-70867728950e".into(),
        }
    }

    fn params() -> Vec<SmsParam> {
        vec![
            SmsParam {
                key: "code".into(),
                value: serde_json::json!(9527),
            },
            SmsParam {
                key: "name".into(),
                value: serde_json::json!("芋 道"),
            },
        ]
    }

    #[test]
    fn aliyun_signature_matches_java() {
        let template_param = to_json(&OrderedParams(&[
            SmsParam {
                key: "code".into(),
                value: serde_json::json!(9527),
            },
            SmsParam {
                key: "name".into(),
                value: serde_json::json!("芋 道*~"),
            },
        ]))
        .unwrap();
        let signed = aliyun_sign(
            "LTAIkey",
            "aliSecret",
            "SendSms",
            vec![
                ("PhoneNumbers", "15601691300".into()),
                ("SignName", "芋道源码".into()),
                ("TemplateCode", "SMS_207945135".into()),
                ("TemplateParam", template_param),
                ("OutId", "1024".into()),
            ],
            &clock("2026-12-05T04:05:06Z"),
        );
        assert_eq!(
            signed.query_string,
            "OutId=1024&PhoneNumbers=15601691300&SignName=%E8%8A%8B%E9%81%93%E6%BA%90%E7%A0%81&TemplateCode=SMS_207945135&TemplateParam=%7B%22code%22%3A9527%2C%22name%22%3A%22%E8%8A%8B%20%E9%81%93%2A~%22%7D"
        );
        assert_eq!(
            signed.authorization,
            "ACS3-HMAC-SHA256 Credential=LTAIkey, SignedHeaders=host;x-acs-action;x-acs-content-sha256;x-acs-date;x-acs-signature-nonce;x-acs-version, Signature=9c2ad970ff680809f2670eac5ad4d997eb21eca66964f2ec303cb3c1aaba6251"
        );
    }

    #[test]
    fn tencent_signature_matches_java() {
        let body = TencentSendBody {
            phone_number_set: ["15601691300"],
            sign_name: "芋道源码",
            sms_sdk_app_id: "1400000001",
            template_id: "1234567",
            template_param_set: params().iter().map(|p| java_string(&p.value)).collect(),
        };
        let payload = to_json(&body).unwrap();
        assert_eq!(
            payload,
            r#"{"PhoneNumberSet":["15601691300"],"SignName":"芋道源码","SmsSdkAppId":"1400000001","TemplateId":"1234567","TemplateParamSet":["9527","芋 道"]}"#
        );
        let headers = tencent_sign(
            "AKIDsecretId",
            "tcSecret",
            "SendSms",
            &payload,
            &clock("2025-12-05T04:05:06Z"),
        );
        let authorization = &headers.iter().find(|h| h.0 == "Authorization").unwrap().1;
        assert_eq!(
            authorization,
            "TC3-HMAC-SHA256 Credential=AKIDsecretId/2025-12-05/sms/tc3_request, SignedHeaders=content-type;host;x-tc-action, Signature=1d2d30911da5ad4013ce3d455fdd2dbfddaedbf1d56253a170157a9fa163580d"
        );
        assert!(headers.contains(&("X-TC-Timestamp", "1764907506".into())));
        let template = to_json(&TencentTemplateBody {
            international: 0,
            template_id_set: [1234567],
        })
        .unwrap();
        assert_eq!(template, r#"{"International":0,"TemplateIdSet":[1234567]}"#);
    }

    #[test]
    fn huawei_signature_matches_java() {
        let body = huawei_body(
            "8824000001",
            "15601691300",
            "tpl id",
            &to_json(&vec!["9527", "芋 道"]).unwrap(),
            Some("https://example.com/cb?a=1"),
            1024,
        );
        assert_eq!(
            body,
            "from=8824000001&to=15601691300&templateId=tpl+id&templateParas=%5B%229527%22%2C%22%E8%8A%8B+%E9%81%93%22%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=1024"
        );
        let headers = huawei_sign(
            "hwAppKey",
            "hwSecret",
            &body,
            &clock("2026-12-05T04:05:06Z"),
        );
        assert!(headers.contains(&(
            "Authorization",
            "SDK-HMAC-SHA256 Access=hwAppKey, SignedHeaders=content-type;host;x-sdk-date, Signature=0cd72680354351f6c1006cc83d5144c190bf7a89e86d69dd2aa78db6ca6ca112".into()
        )));
        // 回调地址为空时整段跳过
        assert_eq!(
            huawei_body("s", "m", "t", "[]", Some(""), 1),
            "from=s&to=m&templateId=t&templateParas=%5B%5D&extend=1"
        );
    }

    #[test]
    fn ordered_params_keep_first_position_and_last_value() {
        let params = [
            SmsParam {
                key: "name".into(),
                value: Value::from("a"),
            },
            SmsParam {
                key: "code".into(),
                value: Value::from(1),
            },
            SmsParam {
                key: "name".into(),
                value: Value::from("b"),
            },
        ];
        assert_eq!(
            to_json(&OrderedParams(&params)).unwrap(),
            r#"{"name":"b","code":1}"#
        );
        assert_eq!(
            ding_talk_content("15601691300", 7, &params),
            "【模拟短信】\n手机号：15601691300\n短信日志编号：7\n模板参数：{name=b, code=1}"
        );
    }

    /// 请求失败的描述不带 URL：钉钉的 `access_token` 等查询参数不能进短信日志与运行日志。
    #[tokio::test]
    async fn request_error_omits_url() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        drop(listener);
        let http = SmsHttp::new().unwrap();
        let error = http
            .execute(
                reqwest::Method::POST,
                &format!("http://127.0.0.1:{port}/robot/send?access_token=tokenMark42&sign=x"),
                &[],
                Some("{}".into()),
            )
            .await
            .unwrap_err();
        assert!(!error.0.is_empty());
        assert!(!error.0.contains("tokenMark42"), "{}", error.0);
        assert!(!error.0.contains("access_token"), "{}", error.0);
        assert!(!error.0.contains("127.0.0.1"), "{}", error.0);
    }

    #[test]
    fn qiniu_signature_matches_java() {
        let params = params();
        let body = to_json(&QiniuSendBody {
            template_id: "tpl-1",
            mobile: "15601691300",
            parameters: OrderedParams(&params),
            seq: "1024".into(),
        })
        .unwrap();
        assert_eq!(
            body,
            r#"{"template_id":"tpl-1","mobile":"15601691300","parameters":{"code":9527,"name":"芋 道"},"seq":"1024"}"#
        );
        let clock = clock("2026-12-05T04:05:06Z");
        let post = qiniu_sign(
            "qnAccess",
            "qnSecret",
            "POST",
            QINIU_SEND_PATH,
            &body,
            &clock,
        );
        assert!(post.contains(&(
            "Authorization",
            "Qiniu qnAccess:alYPgdF97vugJbHqxmfOKbL-xZQ".into()
        )));
        let get = qiniu_sign(
            "qnAccess",
            "qnSecret",
            "GET",
            "/v1/template/tpl-1",
            "",
            &clock,
        );
        assert!(get.contains(&(
            "Authorization",
            "Qiniu qnAccess:Gdk0qEf3sBXb-39-rEnUD_HxL-I".into()
        )));
    }

    #[test]
    fn ding_talk_signature_matches_java() {
        assert_eq!(
            ding_talk_sign("SECdingSecret", 1_764_907_506_000),
            "rnI53A1TVzN+hVwpm7w9KhCQ3iP0DbTrq+FOlYYDsdI="
        );
        assert_eq!(
            ding_talk_content("15601691300", 1024, &params()),
            "【模拟短信】\n手机号：15601691300\n短信日志编号：1024\n模板参数：{code=9527, name=芋 道}"
        );
    }

    fn properties(code: &str, api_key: &str, api_secret: Option<&str>) -> SmsChannelProperties {
        SmsChannelProperties {
            id: 1,
            signature: "芋道".into(),
            code: code.into(),
            api_key: api_key.into(),
            api_secret: api_secret.map(Into::into),
            callback_url: None,
        }
    }

    #[test]
    fn constructor_assertions_follow_java() {
        let http = SmsHttp::new().unwrap();
        let error = |code, key, secret| {
            SmsClient::new(properties(code, key, secret), http.clone())
                .err()
                .map(|e| e.0)
        };
        assert_eq!(
            error(channel_code::TENCENT, "only-one", Some("s")).as_deref(),
            Some("腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]")
        );
        assert_eq!(
            error(channel_code::TENCENT, "a  b", Some("s")).as_deref(),
            Some("腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]")
        );
        assert_eq!(
            error(channel_code::TENCENT, "a b", None).as_deref(),
            Some("apiSecret 不能为空")
        );
        assert_eq!(
            error(channel_code::HUAWEI, "a", Some("s")).as_deref(),
            Some("华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]")
        );
        assert_eq!(
            error(channel_code::QINIU, "a", Some("")).as_deref(),
            Some("apiSecret 不能为空")
        );
        assert_eq!(
            error("YUN_PIAN", "a", Some("s")).as_deref(),
            Some("渠道类型(YUN_PIAN) 不存在")
        );
        let client = SmsClient::new(
            properties(channel_code::TENCENT, " AKID 1400 ", Some("s")),
            http.clone(),
        )
        .unwrap();
        let Kind::Tencent {
            secret_id,
            sdk_app_id,
        } = &client.kind
        else {
            panic!("腾讯云");
        };
        // 按最后一个空格拆分原值（Java subBefore/subAfter(.., true)）
        assert_eq!(
            (secret_id.as_str(), sdk_app_id.as_str()),
            (" AKID 1400", "")
        );
    }

    #[test]
    fn receive_status_parsing_follows_java() {
        let aliyun = parse_receive_status(
            channel_code::ALIYUN,
            r#"[{"phone_number":"13900000001","send_time":"2017-01-01 11:12:13","report_time":"2017-02-02 22:23:24","success":true,"err_code":"DELIVERED","err_msg":"用户接收成功","sms_size":"1","biz_id":"12345","out_id":"67890"}]"#,
        )
        .unwrap();
        assert_eq!(
            aliyun,
            vec![SmsReceiveResp {
                success: true,
                error_code: Some("DELIVERED".into()),
                error_msg: Some("用户接收成功".into()),
                mobile: Some("13900000001".into()),
                receive_time: parse_local_date_time("2017-02-02 22:23:24"),
                serial_no: Some("12345".into()),
                log_id: Some(67890),
            }]
        );
        let tencent = parse_receive_status(
            channel_code::TENCENT,
            r#"[{"user_receive_time":"2015-10-17 08:03:04","nationcode":"86","mobile":"13900000001","report_status":"SUCCESS","errmsg":"DELIVRD","description":"用户短信送达成功","sid":"12345"}]"#,
        )
        .unwrap();
        assert!(tencent[0].success);
        assert_eq!(tencent[0].log_id, None);
        assert_eq!(tencent[0].serial_no.as_deref(), Some("12345"));
        let huawei = parse_receive_status(
            channel_code::HUAWEI,
            "sequence=1&total=1&updateTime=2018-10-31T08%3A43%3A41Z&source=2&smsMsgId=2ea20735&status=DELIVRD&to=%2B8613900000001&extend=1024",
        )
        .unwrap();
        assert_eq!(
            huawei[0].receive_time,
            NaiveDateTime::parse_from_str("2018-10-31 08:43:41", "%Y-%m-%d %H:%M:%S").ok()
        );
        assert_eq!(huawei[0].log_id, Some(1024));
        assert_eq!(huawei[0].mobile.as_deref(), Some("+8613900000001"));
        assert!(
            parse_receive_status(
                channel_code::HUAWEI,
                "status=DELIVRD&updateTime=2018-10-31T08:43:41Z"
            )
            .is_err()
        );
        let qiniu = parse_receive_status(
            channel_code::QINIU,
            r#"{"items":[{"mobile":"13900000001","message_id":"m1","status":"DELIVRD","delivrd_at":1570300211,"error":"DELIVRD","seq":"123"}]}"#,
        )
        .unwrap();
        assert!(qiniu[0].success);
        assert_eq!(qiniu[0].error_msg.as_deref(), Some("DELIVRD"));
        assert_eq!(qiniu[0].error_code, None);
        assert_eq!(qiniu[0].log_id, Some(123));
        assert!(parse_receive_status(channel_code::DEBUG_DING_TALK, "[]").is_err());
    }

    #[test]
    fn java_string_follows_object_to_string() {
        assert_eq!(java_string(&serde_json::json!(1.5)), "1.5");
        assert_eq!(java_string(&serde_json::json!([1, "a"])), "[1, a]");
        assert_eq!(java_string(&serde_json::json!({"k": null})), "{k=null}");
    }
}
