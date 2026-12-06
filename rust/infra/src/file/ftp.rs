//! FTP 存储器，对应 Java `FtpFileClient`（hutool `Ftp`，底层 commons-net）。
//!
//! - 远程路径 `basePath + "/" + path`，与 Java 一样直接拼接；
//! - 连接超时 3s；控制命令单步 10s（Java SO 超时）；数据传输整体 300s；
//! - `mode` 取 `Active` / `Passive`，其它值与 Java `FtpMode.valueOf` 一样报错（500）；
//!   被动模式开启 NAT 兜底（服务端回报内网地址时改用控制连接地址，同 commons-net 默认）；
//! - 每次操作新建连接、用完 `QUIT`（Java 上传复用长连接，语义相同）；
//! - 上传：二进制模式，逐级 `CWD`/`MKD` 建目录后 `STOR`；
//! - 删除：`CWD` 失败报错，`DELE` 的否定应答忽略（Java 忽略 `deleteFile` 返回值，文件不存在不报错）；
//! - 下载：目录或文件 550 时返回 `None`（404），其它失败报错。

use std::future::Future;
use std::net::SocketAddr;
use std::time::Duration;

use suppaftp::tokio::AsyncFtpStream;
use suppaftp::types::FileType;
use suppaftp::{FtpError, FtpResult, Mode, Status};
use tokio::io::AsyncReadExt;
use yudao_framework::{Error, Result};

use super::client::ClientConfig;

const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
const COMMAND_TIMEOUT: Duration = Duration::from_secs(10);
const TRANSFER_TIMEOUT: Duration = Duration::from_secs(300);

pub(super) struct FtpClient<'a> {
    host: &'a str,
    port: u16,
    username: &'a str,
    password: &'a str,
    mode: Mode,
    base_path: &'a str,
}

fn ftp_error(action: &str, error: FtpError) -> Error {
    Error::internal(format!("FTP {action}失败：{error}"))
}

async fn timed<T>(
    action: &str,
    limit: Duration,
    future: impl Future<Output = FtpResult<T>>,
) -> Result<T> {
    match tokio::time::timeout(limit, future).await {
        Ok(result) => result.map_err(|error| ftp_error(action, error)),
        Err(_) => Err(Error::internal(format!("FTP {action}超时"))),
    }
}

/// 拆成 `(目录, 文件名)`；目录为空表示登录目录。
fn split(full: &str) -> (&str, &str) {
    match full.rfind('/') {
        Some(0) => ("/", &full[1..]),
        Some(index) => (&full[..index], &full[index + 1..]),
        None => ("", full),
    }
}

fn is_unavailable(error: &FtpError) -> bool {
    matches!(error, FtpError::UnexpectedResponse(response) if response.status == Status::FileUnavailable)
}

pub(super) fn port_of(port: Option<i64>, protocol: &str) -> Result<u16> {
    port.and_then(|port| u16::try_from(port).ok())
        .ok_or_else(|| Error::internal(format!("{protocol} 端口不正确")))
}

impl<'a> FtpClient<'a> {
    pub(super) fn new(config: &'a ClientConfig) -> Result<Self> {
        let mode = match config.mode.as_deref() {
            Some("Active") => Mode::Active,
            Some("Passive") => Mode::Passive,
            other => {
                return Err(Error::internal(format!(
                    "No enum constant FtpMode.{}",
                    other.unwrap_or("null")
                )));
            }
        };
        Ok(Self {
            host: config.host.as_deref().unwrap_or_default(),
            port: port_of(config.port, "FTP")?,
            username: config.username.as_deref().unwrap_or_default(),
            password: config.password.as_deref().unwrap_or_default(),
            mode,
            base_path: config.base_path.as_deref().unwrap_or_default(),
        })
    }

    fn remote(&self, path: &str) -> String {
        format!("{}/{}", self.base_path, path)
    }

    async fn connect(&self) -> Result<AsyncFtpStream> {
        let addr: SocketAddr = match tokio::time::timeout(
            CONNECT_TIMEOUT,
            tokio::net::lookup_host((self.host, self.port)),
        )
        .await
        {
            Ok(Ok(mut addrs)) => addrs
                .next()
                .ok_or_else(|| Error::internal("FTP 主机解析失败"))?,
            Ok(Err(error)) => return Err(Error::internal(format!("FTP 主机解析失败：{error}"))),
            Err(_) => return Err(Error::internal("FTP 主机解析超时")),
        };
        let mut ftp = timed(
            "连接",
            CONNECT_TIMEOUT,
            AsyncFtpStream::connect_timeout(addr, CONNECT_TIMEOUT),
        )
        .await?;
        ftp = match self.mode {
            Mode::Active => ftp.active_mode(COMMAND_TIMEOUT),
            _ => {
                ftp.set_mode(self.mode);
                ftp.set_passive_nat_workaround(true);
                ftp
            }
        };
        timed(
            "登录",
            COMMAND_TIMEOUT,
            ftp.login(self.username, self.password),
        )
        .await?;
        timed(
            "设置二进制模式",
            COMMAND_TIMEOUT,
            ftp.transfer_type(FileType::Binary),
        )
        .await?;
        Ok(ftp)
    }

    async fn close(mut ftp: AsyncFtpStream) {
        let _ = tokio::time::timeout(COMMAND_TIMEOUT, ftp.quit()).await;
    }

    pub(super) async fn upload(&self, path: &str, content: &[u8]) -> Result<()> {
        let full = self.remote(path);
        let (dir, name) = split(&full);
        let mut ftp = self.connect().await?;
        let result = async {
            // hutool `mkDirs`：绝对路径先回根目录，再逐级进入，不存在就创建
            if dir.starts_with('/') {
                timed("切换目录", COMMAND_TIMEOUT, ftp.cwd("/")).await?;
            }
            for segment in dir.split('/').filter(|segment| !segment.is_empty()) {
                if timed("切换目录", COMMAND_TIMEOUT, ftp.cwd(segment))
                    .await
                    .is_err()
                {
                    let made = timed("创建目录", COMMAND_TIMEOUT, ftp.mkdir(segment)).await;
                    timed("切换目录", COMMAND_TIMEOUT, ftp.cwd(segment))
                        .await
                        .map_err(|error| made.err().unwrap_or(error))?;
                }
            }
            let mut reader = content;
            timed(
                &format!("上传文件到目标目录 ({full}) "),
                TRANSFER_TIMEOUT,
                ftp.put_file(name, &mut reader),
            )
            .await
            .map(|_| ())
        }
        .await;
        Self::close(ftp).await;
        result
    }

    pub(super) async fn delete(&self, path: &str) -> Result<()> {
        let full = self.remote(path);
        let (dir, name) = split(&full);
        let mut ftp = self.connect().await?;
        let result = async {
            if !dir.is_empty() {
                timed("切换目录", COMMAND_TIMEOUT, ftp.cwd(dir)).await?;
            }
            match tokio::time::timeout(COMMAND_TIMEOUT, ftp.rm(name)).await {
                Ok(Ok(())) | Ok(Err(FtpError::UnexpectedResponse(_))) => Ok(()),
                Ok(Err(error)) => Err(ftp_error("删除文件", error)),
                Err(_) => Err(Error::internal("FTP 删除文件超时")),
            }
        }
        .await;
        Self::close(ftp).await;
        result
    }

    pub(super) async fn get_content(&self, path: &str) -> Result<Option<Vec<u8>>> {
        let full = self.remote(path);
        let (dir, name) = split(&full);
        let mut ftp = self.connect().await?;
        let result = async {
            if !dir.is_empty() {
                match tokio::time::timeout(COMMAND_TIMEOUT, ftp.cwd(dir)).await {
                    Ok(Ok(())) => {}
                    Ok(Err(error)) if is_unavailable(&error) => return Ok(None),
                    Ok(Err(error)) => {
                        return Err(ftp_error(&format!("切换到目录 ({dir}) "), error));
                    }
                    Err(_) => return Err(Error::internal("FTP 切换目录超时")),
                }
            }
            let read = async {
                let mut stream = match ftp.retr_as_stream(name).await {
                    Ok(stream) => stream,
                    Err(error) if is_unavailable(&error) => return Ok(None),
                    Err(error) => return Err(error),
                };
                let mut content = Vec::new();
                stream
                    .read_to_end(&mut content)
                    .await
                    .map_err(FtpError::ConnectionError)?;
                stream.finish().await?;
                Ok(Some(content))
            };
            timed(&format!("读取文件 ({full}) "), TRANSFER_TIMEOUT, read).await
        }
        .await;
        Self::close(ftp).await;
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn split_path() {
        assert_eq!(split("/home/a/b.png"), ("/home/a", "b.png"));
        assert_eq!(split("b.png"), ("", "b.png"));
        assert_eq!(split("/b.png"), ("/", "b.png"));
        assert_eq!(port_of(Some(21), "FTP").unwrap(), 21);
        assert!(port_of(Some(70000), "FTP").is_err());
        assert!(port_of(None, "FTP").is_err());
    }
}
