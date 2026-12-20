use std::env;

/// 数据库连接串，必填，例如 `mysql://root:123456@127.0.0.1:3306/ruoyi-vue-pro`。
pub const DATABASE_URL_ENV: &str = "YUDAO_DATABASE_URL";
/// Redis 连接串，必填，例如 `redis://:password@127.0.0.1:6379/0`。
pub const REDIS_URL_ENV: &str = "YUDAO_REDIS_URL";
/// 时区（IANA 名称），用于 `LocalDateTime` 与时间戳互转，默认 `Asia/Shanghai`，对应 Java 默认时区。
pub const TIME_ZONE_ENV: &str = "YUDAO_TIME_ZONE";
/// 日志级别：tracing `EnvFilter` 的 `RUST_LOG` 语法，未设置或不合法时取 [`DEFAULT_LOG_LEVEL`]。
pub const LOG_LEVEL_ENV: &str = "RUST_LOG";
pub const DEFAULT_LOG_LEVEL: &str = "info";

/// 共享运行配置：数据库、Redis 与时区。日志级别由 server 按 [`LOG_LEVEL_ENV`] 初始化。
///
/// 连接串里有密码，不派生 `Debug`，避免写进日志。
pub struct RuntimeConfig {
    pub database_url: String,
    pub redis_url: String,
    pub time_zone: Option<String>,
}

impl RuntimeConfig {
    pub fn from_env() -> Result<Self, ConfigError> {
        Ok(Self {
            database_url: required(DATABASE_URL_ENV)?,
            redis_url: required(REDIS_URL_ENV)?,
            time_zone: optional(TIME_ZONE_ENV),
        })
    }
}

#[derive(Debug, thiserror::Error)]
pub enum ConfigError {
    #[error("缺少环境变量 {0}")]
    Missing(&'static str),
    #[error("环境变量 {name} 的值 {value:?} 不合法")]
    Invalid { name: &'static str, value: String },
}

/// 必填的环境变量，未设置或为空时报错。
pub fn required(name: &'static str) -> Result<String, ConfigError> {
    optional(name).ok_or(ConfigError::Missing(name))
}

/// 可选的环境变量，空值按未设置处理。
pub fn optional(name: &'static str) -> Option<String> {
    env::var(name).ok().filter(|value| !value.is_empty())
}

/// `true`/`false` 开关，未设置时取默认值，其它取值报错。
pub fn bool_value(name: &'static str, default: bool) -> Result<bool, ConfigError> {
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
