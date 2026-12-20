//! 共享运行配置，从环境变量读取（根规范第 9.2 节 #1）。server 读取它并组合 system、infra 的配置，
//! framework 不反向依赖业务。

mod runtime;

pub use runtime::{
    ConfigError, DATABASE_URL_ENV, DEFAULT_LOG_LEVEL, LOG_LEVEL_ENV, REDIS_URL_ENV, RuntimeConfig,
    TIME_ZONE_ENV, bool_value, optional, required,
};
