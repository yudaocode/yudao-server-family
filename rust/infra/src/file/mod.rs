//! 文件存储与文件配置，对应 Java `FileController`、`FileConfigController` 及其 service。
//!
//! 存储器：DB（1）、LOCAL（10）、FTP（11）、SFTP（12）、S3（20），见 `client.rs` 分派。
//! 元数据与存储内容的一致性策略见 `service.rs` 模块说明。

mod client;
mod dto;
mod file_config;
mod ftp;
mod handler;
mod local;
mod mime;
mod path;
mod s3;
mod service;
mod sftp;

pub(crate) use handler::admin_router;
