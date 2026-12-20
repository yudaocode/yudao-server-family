//! Redis 连接与通用适配。

mod connection;

pub use connection::{RedisConnection, connect};
