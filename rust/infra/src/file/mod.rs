//! 文件存储与文件配置，对应 Java `FileController`、`FileConfigController` 及其 service。
//!
//! 存储器：DB（1）、LOCAL（10）、FTP（11）、SFTP（12）、S3（20），见 `client/dispatch.rs` 分派。
//! 元数据与存储内容的一致性策略见 `service.rs` 模块说明。

mod client;
mod disposition;
mod dto;
mod file_config;
mod filetype;
pub(crate) mod handler;
mod mime;
mod path;
mod service;

pub(crate) use client::FileClients;
pub(crate) use handler::admin_router;
