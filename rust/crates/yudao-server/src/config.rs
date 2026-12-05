//! 运行配置，从环境变量读取。

use std::env;
use std::net::SocketAddr;
use std::path::PathBuf;

use yudao_framework::push::PushConfig;
use yudao_module_system::{CaptchaConfig, CaptchaMode, SmsCodeConfig, SystemConfig};

/// 数据库连接串，必填，例如 `mysql://root:123456@127.0.0.1:3306/ruoyi-vue-pro`。
pub const DATABASE_URL_ENV: &str = "YUDAO_DATABASE_URL";
/// Redis 连接串，必填，例如 `redis://:password@127.0.0.1:6379/0`。
pub const REDIS_URL_ENV: &str = "YUDAO_REDIS_URL";
/// 监听地址，默认 `127.0.0.1:48080`（与 Java `server.port` 相同的端口）。
pub const SERVER_ADDR_ENV: &str = "YUDAO_SERVER_ADDR";
const DEFAULT_SERVER_ADDR: &str = "127.0.0.1:48080";
/// 时区（IANA 名称），用于 `LocalDateTime` 与时间戳互转，默认 `Asia/Shanghai`，对应 Java 默认时区。
pub const TIME_ZONE_ENV: &str = "YUDAO_TIME_ZONE";
/// 登录是否校验验证码，`true`/`false`，默认 `true`，对应 Java `yudao.captcha.enable`。
pub const CAPTCHA_ENABLE_ENV: &str = "YUDAO_CAPTCHA_ENABLE";
/// 验证码类型 `blockPuzzle`（默认）、`clickWord`、`pictureWord` 或 `default`（按请求分发三种），对应 `aj.captcha.type`。
pub const CAPTCHA_TYPE_ENV: &str = "YUDAO_CAPTCHA_TYPE";
/// 验证码水印文字，默认 `芋道源码`，对应 `aj.captcha.water-mark`。
pub const CAPTCHA_WATER_MARK_ENV: &str = "YUDAO_CAPTCHA_WATER_MARK";
/// 中文字体文件路径（水印、文字点选），默认用内置的 Noto Sans SC Bold 子集；配置后读不了则启动失败。
pub const CAPTCHA_FONT_ENV: &str = "YUDAO_CAPTCHA_FONT";
/// 图片文字验证码的字体文件路径，默认用内置的 Noto Sans Bold 子集；配置后读不了则启动失败。
pub const CAPTCHA_PICTURE_FONT_ENV: &str = "YUDAO_CAPTCHA_PICTURE_FONT";
/// 短信验证码的最小值、最大值（含），对应 `yudao.sms-code.begin-code`、`end-code`；默认 `100000`、`999999`。
/// 验证码长度取最大值的位数。
pub const SMS_CODE_BEGIN_ENV: &str = "YUDAO_SMS_CODE_BEGIN";
pub const SMS_CODE_END_ENV: &str = "YUDAO_SMS_CODE_END";

/// 是否记录 API 访问日志 `true`/`false`，默认 `true`，对应 Java `yudao.access-log.enable`。
pub const ACCESS_LOG_ENABLE_ENV: &str = "YUDAO_ACCESS_LOG_ENABLE";
/// 是否开启 WebSocket（`/infra/ws`），对应 Java `yudao.websocket.enable`，默认 `true`。
pub const WEBSOCKET_ENABLE_ENV: &str = "YUDAO_WEBSOCKET_ENABLE";
/// 是否开启 SSE（`/infra/sse/connect`），对应 Java `yudao.sse.enable`，默认 `false`。
pub const SSE_ENABLE_ENV: &str = "YUDAO_SSE_ENABLE";
/// 字段加密（数据源密码等）的 AES 密钥，16 字节，默认与 Java `mybatis-plus.encryptor.password` 相同。
pub const ENCRYPTOR_PASSWORD_ENV: &str = "YUDAO_ENCRYPTOR_PASSWORD";

/// 连接串里有密码，不派生 `Debug`，避免写进日志。
pub struct Config {
    pub database_url: String,
    pub redis_url: String,
    pub server_addr: SocketAddr,
    pub time_zone: Option<String>,
    pub system: SystemConfig,
    pub access_log_enable: bool,
    pub push: PushConfig,
    pub encryptor_password: String,
}

#[derive(Debug, thiserror::Error)]
pub enum ConfigError {
    #[error("缺少环境变量 {0}")]
    Missing(&'static str),
    #[error("环境变量 {name} 的值 {value:?} 不合法")]
    Invalid { name: &'static str, value: String },
}

fn required(name: &'static str) -> Result<String, ConfigError> {
    env::var(name)
        .ok()
        .filter(|value| !value.is_empty())
        .ok_or(ConfigError::Missing(name))
}

fn optional(name: &'static str) -> Option<String> {
    env::var(name).ok().filter(|value| !value.is_empty())
}

fn bool_value(name: &'static str, default: bool) -> Result<bool, ConfigError> {
    match optional(name).as_deref() {
        None => Ok(default),
        Some("true") => Ok(true),
        Some("false") => Ok(false),
        Some(value) => Err(ConfigError::Invalid {
            name,
            value: value.to_owned(),
        }),
    }
}

fn u32_value(name: &'static str, default: u32) -> Result<u32, ConfigError> {
    match optional(name) {
        None => Ok(default),
        Some(value) => value
            .parse()
            .map_err(|_| ConfigError::Invalid { name, value }),
    }
}

impl Config {
    pub fn from_env() -> Result<Self, ConfigError> {
        let database_url = required(DATABASE_URL_ENV)?;
        let redis_url = required(REDIS_URL_ENV)?;
        let addr = optional(SERVER_ADDR_ENV).unwrap_or_else(|| DEFAULT_SERVER_ADDR.to_owned());
        let server_addr = addr.parse().map_err(|_| ConfigError::Invalid {
            name: SERVER_ADDR_ENV,
            value: addr.clone(),
        })?;
        let mut captcha = CaptchaConfig::default();
        if let Some(value) = optional(CAPTCHA_TYPE_ENV) {
            captcha.mode = CaptchaMode::parse(&value).ok_or(ConfigError::Invalid {
                name: CAPTCHA_TYPE_ENV,
                value,
            })?;
        }
        if let Some(value) = optional(CAPTCHA_WATER_MARK_ENV) {
            captcha.water_mark = value;
        }
        captcha.font = optional(CAPTCHA_FONT_ENV).map(PathBuf::from);
        captcha.picture_font = optional(CAPTCHA_PICTURE_FONT_ENV).map(PathBuf::from);
        let defaults = SmsCodeConfig::default();
        let sms_code = SmsCodeConfig {
            begin_code: u32_value(SMS_CODE_BEGIN_ENV, defaults.begin_code)?,
            end_code: u32_value(SMS_CODE_END_ENV, defaults.end_code)?,
            ..defaults
        };
        // 验证码列为 varchar(6)；最小值大于最大值时没有可取的值
        if sms_code.end_code > 999_999 || sms_code.begin_code > sms_code.end_code {
            return Err(ConfigError::Invalid {
                name: SMS_CODE_END_ENV,
                value: sms_code.end_code.to_string(),
            });
        }
        let system = SystemConfig {
            captcha_enable: bool_value(CAPTCHA_ENABLE_ENV, true)?,
            captcha,
            sms_code,
            sms_api_base_override: None,
            social_api_base_override: None,
        };
        Ok(Self {
            database_url,
            redis_url,
            server_addr,
            time_zone: optional(TIME_ZONE_ENV),
            system,
            access_log_enable: bool_value(ACCESS_LOG_ENABLE_ENV, true)?,
            push: PushConfig {
                websocket_enable: bool_value(WEBSOCKET_ENABLE_ENV, true)?,
                sse_enable: bool_value(SSE_ENABLE_ENV, false)?,
                ..PushConfig::default()
            },
            encryptor_password: optional(ENCRYPTOR_PASSWORD_ENV)
                .unwrap_or_else(|| yudao_framework::crypto::DEFAULT_ENCRYPTOR_PASSWORD.to_owned()),
        })
    }
}
