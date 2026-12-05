//! 运行配置，从环境变量读取。

use std::env;
use std::net::SocketAddr;

/// 数据库连接串，必填，例如 `mysql://root:123456@127.0.0.1:3306/ruoyi-vue-pro`。
pub const DATABASE_URL_ENV: &str = "YUDAO_DATABASE_URL";
/// 监听地址，默认 `127.0.0.1:48080`（与 Java `server.port` 相同的端口）。
pub const SERVER_ADDR_ENV: &str = "YUDAO_SERVER_ADDR";
const DEFAULT_SERVER_ADDR: &str = "127.0.0.1:48080";

/// 连接串里有密码，不派生 `Debug`，避免写进日志。
pub struct Config {
    pub database_url: String,
    pub server_addr: SocketAddr,
}

#[derive(Debug, thiserror::Error)]
pub enum ConfigError {
    #[error("缺少环境变量 {0}")]
    Missing(&'static str),
    #[error("环境变量 {name} 的值 {value:?} 不是合法的监听地址")]
    InvalidAddr { name: &'static str, value: String },
}

impl Config {
    pub fn from_env() -> Result<Self, ConfigError> {
        let database_url = env::var(DATABASE_URL_ENV)
            .ok()
            .filter(|url| !url.is_empty())
            .ok_or(ConfigError::Missing(DATABASE_URL_ENV))?;
        let addr = env::var(SERVER_ADDR_ENV).unwrap_or_else(|_| DEFAULT_SERVER_ADDR.to_owned());
        let server_addr = addr.parse().map_err(|_| ConfigError::InvalidAddr {
            name: SERVER_ADDR_ENV,
            value: addr.clone(),
        })?;
        Ok(Self {
            database_url,
            server_addr,
        })
    }
}
