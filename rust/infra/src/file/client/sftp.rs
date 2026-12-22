//! SFTP 存储器，对应 Java `SftpFileClient`（hutool `Sftp`，底层 JSch）。
//!
//! - 只支持密码认证；与 Java（hutool `StrictHostKeyChecking=no`）一样**不校验主机指纹**，
//!   部署时应只指向可信网络内的 SFTP 服务；Java 额外开启的 `ssh-dss` 旧算法不支持；
//! - 远程路径 `basePath + "/" + path`；连接超时 3s，单步 10s，数据传输整体 300s；
//! - 每次操作新建 SSH 会话，用完断开；
//! - 上传：逐级建目录（hutool `mkDirs`），覆盖写入；
//! - 下载：与 Java 一样文件不存在也报错（500），不返回 404；
//! - 删除：远端文件不存在时同 Java 的 `rm` 报错（500）；服务层先删内容再删记录，报错时记录还没删。

use std::future::Future;
use std::sync::Arc;
use std::time::Duration;

use russh::Disconnect;
use russh::client::{Config, Handle, Handler};
use russh::keys::PublicKeyOrCertificate;
use russh_sftp::client::SftpSession;
use yudao_framework::{Error, Result};

use super::config::ClientConfig;
use super::ftp::port_of;

const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
const COMMAND_TIMEOUT: Duration = Duration::from_secs(10);
const TRANSFER_TIMEOUT: Duration = Duration::from_secs(300);

/// 接受任何主机密钥，对齐 Java `StrictHostKeyChecking=no`。
struct AcceptAnyHostKey;

impl Handler for AcceptAnyHostKey {
    type Error = russh::Error;

    async fn check_server_key(
        &mut self,
        _server_public_key: &PublicKeyOrCertificate,
    ) -> std::result::Result<bool, Self::Error> {
        Ok(true)
    }
}

async fn timed<T, E: std::fmt::Display>(
    action: &str,
    limit: Duration,
    future: impl Future<Output = std::result::Result<T, E>>,
) -> Result<T> {
    match tokio::time::timeout(limit, future).await {
        Ok(result) => {
            result.map_err(|error| Error::internal(format!("SFTP {action}失败：{error}")))
        }
        Err(_) => Err(Error::internal(format!("SFTP {action}超时"))),
    }
}

pub(super) struct SftpClient<'a> {
    host: &'a str,
    port: u16,
    username: &'a str,
    password: &'a str,
    base_path: &'a str,
}

struct Connection {
    handle: Handle<AcceptAnyHostKey>,
    sftp: SftpSession,
}

impl Connection {
    async fn close(self) {
        let _ = tokio::time::timeout(COMMAND_TIMEOUT, async {
            let _ = self.sftp.close().await;
            let _ = self
                .handle
                .disconnect(Disconnect::ByApplication, "", "en")
                .await;
        })
        .await;
    }
}

impl<'a> SftpClient<'a> {
    pub(super) fn new(config: &'a ClientConfig) -> Result<Self> {
        Ok(Self {
            host: config.host.as_deref().unwrap_or_default(),
            port: port_of(config.port, "SFTP")?,
            username: config.username.as_deref().unwrap_or_default(),
            password: config.password.as_deref().unwrap_or_default(),
            base_path: config.base_path.as_deref().unwrap_or_default(),
        })
    }

    fn remote(&self, path: &str) -> String {
        format!("{}/{}", self.base_path, path)
    }

    async fn connect(&self) -> Result<Connection> {
        let config = Arc::new(Config::default());
        let mut handle = timed(
            "连接",
            CONNECT_TIMEOUT,
            russh::client::connect(config, (self.host, self.port), AcceptAnyHostKey),
        )
        .await?;
        let auth = timed(
            "认证",
            COMMAND_TIMEOUT,
            handle.authenticate_password(self.username, self.password),
        )
        .await?;
        if !auth.success() {
            return Err(Error::internal("SFTP 认证失败：用户名或密码不正确"));
        }
        let channel = timed("打开通道", COMMAND_TIMEOUT, handle.channel_open_session()).await?;
        timed(
            "请求子系统",
            COMMAND_TIMEOUT,
            channel.request_subsystem(true, "sftp"),
        )
        .await?;
        let sftp = timed(
            "初始化会话",
            COMMAND_TIMEOUT,
            SftpSession::new(channel.into_stream()),
        )
        .await?;
        sftp.set_timeout(COMMAND_TIMEOUT.as_secs());
        Ok(Connection { handle, sftp })
    }

    pub(super) async fn upload(&self, path: &str, content: &[u8]) -> Result<()> {
        let full = self.remote(path);
        let connection = self.connect().await?;
        let result = async {
            let sftp = &connection.sftp;
            if let Some(index) = full.rfind('/').filter(|index| *index > 0) {
                let dir = &full[..index];
                let mut current = String::new();
                if dir.starts_with('/') {
                    current.push('/');
                }
                for segment in dir.split('/').filter(|segment| !segment.is_empty()) {
                    if !current.is_empty() && !current.ends_with('/') {
                        current.push('/');
                    }
                    current.push_str(segment);
                    let exists = matches!(
                        tokio::time::timeout(COMMAND_TIMEOUT, sftp.metadata(current.as_str())).await,
                        Ok(Ok(meta)) if meta.is_dir()
                    );
                    if !exists {
                        let made =
                            timed("创建目录", COMMAND_TIMEOUT, sftp.create_dir(current.as_str()))
                                .await;
                        // 并发创建时目录可能已被别人建好
                        let now_dir = matches!(
                            tokio::time::timeout(COMMAND_TIMEOUT, sftp.metadata(current.as_str())).await,
                            Ok(Ok(meta)) if meta.is_dir()
                        );
                        if !now_dir {
                            made?;
                        }
                    }
                }
            }
            timed(
                &format!("上传文件到目标目录 ({full}) "),
                TRANSFER_TIMEOUT,
                sftp.write(full.as_str(), content),
            )
            .await
        }
        .await;
        connection.close().await;
        result
    }

    pub(super) async fn delete(&self, path: &str) -> Result<()> {
        let full = self.remote(path);
        let connection = self.connect().await?;
        // Java SftpFileClient.rm 的文件缺失也是错误，保留元数据以供排查。
        let result = timed(
            "删除文件",
            COMMAND_TIMEOUT,
            connection.sftp.remove_file(full.as_str()),
        )
        .await;
        connection.close().await;
        result
    }

    pub(super) async fn get_content(&self, path: &str) -> Result<Vec<u8>> {
        let full = self.remote(path);
        let connection = self.connect().await?;
        let result = timed(
            &format!("读取文件 ({full}) "),
            TRANSFER_TIMEOUT,
            connection.sftp.read(full.as_str()),
        )
        .await;
        connection.close().await;
        result
    }
}
