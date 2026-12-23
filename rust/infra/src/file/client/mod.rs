//! 文件存储器，对应 Java `framework.file.core.client`：`config`（存储配置与 `FileStorageEnum`）、`dispatch`
//! （`FileClient` 按存储类型分派），以及各存储协议 `local`、`ftp`、`sftp`、`s3`。

mod config;
mod convert;
mod dispatch;
mod ftp;
mod local;
mod s3;
mod sftp;

pub(in crate::file) use config::{ClientConfig, Storage};
pub(in crate::file) use dispatch::FileClient;
pub(crate) use dispatch::FileClients;
