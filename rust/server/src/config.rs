//! 运行配置，从环境变量读取：数据库、Redis、时区等共享部分取 [`yudao_framework::config`]，
//! 这里组合 system、infra 与推送的配置。

use std::env;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::time::Duration;

use yudao_framework::config::{ConfigError, RuntimeConfig, bool_value, optional};
use yudao_framework::sse::SseConfig;
use yudao_framework::websocket::{SenderBrokers, SenderNames, SenderType, WebSocketConfig};
use yudao_module_infra::CodegenBackend;
use yudao_module_system::{CaptchaConfig, CaptchaMode, SmsCodeConfig, SystemConfig};

/// 监听地址，默认 `127.0.0.1:48080`（与 Java `server.port` 相同的端口）。
pub const SERVER_ADDR_ENV: &str = "YUDAO_SERVER_ADDR";
const DEFAULT_SERVER_ADDR: &str = "127.0.0.1:48080";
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
/// 代码生成的后端语言 `rust`（默认，Rust 原生代码，不在范围内的表照旧输出 Java）或 `java`（Java 原版文件），
/// 大小写不敏感，见 `yudao_module_infra::CodegenBackend`。
pub const CODEGEN_BACKEND_ENV: &str = "YUDAO_CODEGEN_BACKEND";

/// WebSocket、SSE 的发送器 `local`（默认）、`redis`、`kafka`、`rabbitmq`、`rocketmq`（大小写不敏感），
/// 对应 Java `yudao.websocket.sender-type`、`yudao.sse.sender-type`。`redis` 复用 [`yudao_framework::config::REDIS_URL_ENV`]；
/// 除 `local` 外需要用 cargo 特性 `ws-redis`、`mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编译，
/// 选择未编入的发送器时启动失败。
pub const WEBSOCKET_SENDER_TYPE_ENV: &str = "YUDAO_WEBSOCKET_SENDER_TYPE";
pub const SSE_SENDER_TYPE_ENV: &str = "YUDAO_SSE_SENDER_TYPE";
/// MQ 名称，前缀为 `YUDAO_WEBSOCKET_SENDER_` 或 `YUDAO_SSE_SENDER_`，后接 `TOPIC`（Kafka、RocketMQ
/// 主题）、`CONSUMER_GROUP`（Kafka、RocketMQ 消费组）、`EXCHANGE`、`QUEUE`（RabbitMQ）。默认值同
/// Java `application.yaml`，如 `yudao-server-websocket`、`yudao-server-sse-consumer`。
const WEBSOCKET_SENDER_PREFIX: &str = "YUDAO_WEBSOCKET_SENDER_";
const SSE_SENDER_PREFIX: &str = "YUDAO_SSE_SENDER_";
/// Kafka 地址（逗号分隔），对应 `spring.kafka.bootstrap-servers`，默认 `localhost:9092`。
pub const KAFKA_BOOTSTRAP_SERVERS_ENV: &str = "YUDAO_KAFKA_BOOTSTRAP_SERVERS";
/// RabbitMQ 连接串，如 `amqp://guest:guest@localhost:5672/%2f`（默认）。
pub const RABBITMQ_URL_ENV: &str = "YUDAO_RABBITMQ_URL";
/// RocketMQ NameServer，对应 `rocketmq.name-server`，默认 `127.0.0.1:9876`。
pub const ROCKETMQ_NAME_SERVER_ENV: &str = "YUDAO_ROCKETMQ_NAME_SERVER";

/// 连接串里有密码，不派生 `Debug`，避免写进日志。
pub struct Config {
    /// 数据库、Redis 与时区。
    pub runtime: RuntimeConfig,
    pub server_addr: SocketAddr,
    pub system: SystemConfig,
    pub access_log_enable: bool,
    /// 公开 OpenAPI JSON 文档，默认关闭。
    pub openapi_enable: bool,
    pub job_cluster_enable: bool,
    pub websocket: WebSocketConfig,
    pub sse: SseConfig,
    /// WebSocket、SSE 总线发送器的消息服务地址（Redis 取 [`yudao_framework::config::REDIS_URL_ENV`]）。
    pub sender_brokers: SenderBrokers,
    pub encryptor_password: String,
    pub codegen_backend: CodegenBackend,
}

fn sender_type(name: &'static str) -> Result<SenderType, ConfigError> {
    match optional(name) {
        None => Ok(SenderType::Local),
        Some(value) => SenderType::parse(&value).ok_or(ConfigError::Invalid { name, value }),
    }
}

/// 读取 `{prefix}TOPIC` 等，未设置时取默认值。
fn sender_names(prefix: &'static str, defaults: SenderNames) -> SenderNames {
    let get = |suffix: &str, default: String| {
        env::var(format!("{prefix}{suffix}"))
            .ok()
            .filter(|value| !value.is_empty())
            .unwrap_or(default)
    };
    SenderNames {
        topic: get("TOPIC", defaults.topic),
        consumer_group: get("CONSUMER_GROUP", defaults.consumer_group),
        exchange: get("EXCHANGE", defaults.exchange),
        queue: get("QUEUE", defaults.queue),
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

/// 推送间隔。纯数字表示毫秒，带单位时支持 1m30s、500ms 等组合。
fn parse_interval(value: &str) -> Option<Duration> {
    let mut rest = value;
    let mut millis = 0u64;
    while !rest.is_empty() {
        let n = rest.bytes().take_while(u8::is_ascii_digit).count();
        let number = rest[..n].parse::<u64>().ok()?;
        let unit = &rest[n..];
        let (factor, next) = if unit.is_empty() && rest == value {
            (1, "")
        } else if let Some(next) = unit.strip_prefix("ms") {
            (1, next)
        } else if let Some(next) = unit.strip_prefix('s') {
            (1000, next)
        } else if let Some(next) = unit.strip_prefix('m') {
            (60_000, next)
        } else {
            (3_600_000, unit.strip_prefix('h')?)
        };
        millis = millis.checked_add(number.checked_mul(factor)?)?;
        rest = next;
    }
    let duration = Duration::from_millis(millis);
    if millis == 0 {
        return None;
    }
    std::time::Instant::now().checked_add(duration)?;
    Some(duration)
}

fn interval(name: &'static str, default: Duration) -> Result<Duration, ConfigError> {
    match optional(name) {
        Some(value) => parse_interval(&value).ok_or(ConfigError::Invalid { name, value }),
        None => Ok(default),
    }
}

#[test]
fn push_interval_units_and_invalid_values() {
    assert_eq!(parse_interval("25"), Some(Duration::from_millis(25)));
    assert_eq!(
        parse_interval("1h1m2s500ms"),
        Some(Duration::from_millis(3_662_500))
    );
    for value in ["0", "0s", "5s12", "-1", "123abc", "18446744073709551615h"] {
        assert_eq!(parse_interval(value), None, "{value}");
    }
}

impl Config {
    pub fn from_env() -> Result<Self, ConfigError> {
        let runtime = RuntimeConfig::from_env()?;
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
            // 共享 E2E 使用宿主环回的社交平台替身。仅传入非零端口，不能改写目标主机。
            social_api_base_override: optional("YUDAO_TEST_SOCIAL_PORT")
                .map(|value| {
                    value
                        .parse::<std::num::NonZeroU16>()
                        .map(|port| format!("http://127.0.0.1:{port}"))
                        .map_err(|_| ConfigError::Invalid {
                            name: "YUDAO_TEST_SOCIAL_PORT",
                            value,
                        })
                })
                .transpose()?,
        };
        let sender_brokers = SenderBrokers {
            redis_url: Some(runtime.redis_url.clone()),
            kafka_bootstrap_servers: optional(KAFKA_BOOTSTRAP_SERVERS_ENV),
            rabbitmq_url: optional(RABBITMQ_URL_ENV),
            rocketmq_name_server: optional(ROCKETMQ_NAME_SERVER_ENV),
        };
        let websocket = WebSocketConfig::default();
        let sse = SseConfig::default();
        let recheck = interval(
            "YUDAO_PUSH_RECHECK_INTERVAL",
            websocket.credential_check_interval,
        )?;
        Ok(Self {
            runtime,
            server_addr,
            system,
            access_log_enable: bool_value(ACCESS_LOG_ENABLE_ENV, true)?,
            openapi_enable: bool_value("YUDAO_OPENAPI_ENABLE", false)?,
            job_cluster_enable: bool_value("YUDAO_JOB_CLUSTER_ENABLE", false)?,
            websocket: WebSocketConfig {
                enable: bool_value(WEBSOCKET_ENABLE_ENV, true)?,
                sender: sender_type(WEBSOCKET_SENDER_TYPE_ENV)?,
                names: sender_names(WEBSOCKET_SENDER_PREFIX, SenderNames::websocket_default()),
                credential_check_interval: interval(
                    "YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL",
                    recheck,
                )?,
                ..websocket
            },
            sse: SseConfig {
                enable: bool_value(SSE_ENABLE_ENV, false)?,
                sender: sender_type(SSE_SENDER_TYPE_ENV)?,
                names: sender_names(SSE_SENDER_PREFIX, SenderNames::sse_default()),
                credential_check_interval: recheck,
                heartbeat_interval: interval(
                    "YUDAO_SSE_HEARTBEAT_INTERVAL",
                    sse.heartbeat_interval,
                )?,
                retry_interval: interval("YUDAO_SSE_RETRY_INTERVAL", sse.retry_interval)?,
                ..sse
            },
            sender_brokers,
            encryptor_password: optional(ENCRYPTOR_PASSWORD_ENV).unwrap_or_else(|| {
                yudao_framework::db::encrypt::DEFAULT_ENCRYPTOR_PASSWORD.to_owned()
            }),
            codegen_backend: match optional(CODEGEN_BACKEND_ENV) {
                None => CodegenBackend::default(),
                Some(value) => CodegenBackend::parse(&value).ok_or(ConfigError::Invalid {
                    name: CODEGEN_BACKEND_ENV,
                    value,
                })?,
            },
        })
    }
}
