//! SSE 与优雅停机：起真实的 `yudao-server` 进程（`YUDAO_SSE_ENABLE=true`），建两条 SSE 连接后发
//! SIGTERM，连接应很快收到 `close: SHUTDOWN`（`reconnect=true`，Java `SseEmitterSessionManager#shutdown`）
//! 并结束，进程随即正常退出，不等 30 分钟的 emitter 超时。
//!
//! 令牌经进程内应用登录取得（与子进程共用测试库和 Redis）。单独成测试二进制，避免与其它用例并行时
//! 子进程的定时任务互相干扰。
#![cfg(unix)]

mod common;

use std::io::{BufRead, BufReader};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use common::{DATABASE_URL_ENV, Fixture, REDIS_URL_ENV, TestApp};
use serde_json::json;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

/// 子进程守卫：用例失败时强制结束，不留下进程。
struct Server {
    child: Child,
    logs: Arc<Mutex<Vec<String>>>,
}

impl Drop for Server {
    fn drop(&mut self) {
        if matches!(self.child.try_wait(), Ok(None)) {
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }
}

impl Server {
    fn start() -> Self {
        let mut command = Command::new(env!("CARGO_BIN_EXE_yudao-server"));
        command
            .env_clear()
            .env(
                "YUDAO_DATABASE_URL",
                std::env::var(DATABASE_URL_ENV).unwrap(),
            )
            .env("YUDAO_REDIS_URL", std::env::var(REDIS_URL_ENV).unwrap())
            .env("YUDAO_SERVER_ADDR", "127.0.0.1:0")
            .env("YUDAO_SSE_ENABLE", "true")
            .env("YUDAO_CAPTCHA_ENABLE", "false")
            .env("RUST_LOG", "info")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        if let Ok(home) = std::env::var("HOME") {
            command.env("HOME", home);
        }
        let mut child = command.spawn().expect("启动 yudao-server 失败");
        let stdout = child.stdout.take().unwrap();
        let logs = Arc::new(Mutex::new(Vec::new()));
        let sink = logs.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                sink.lock().unwrap().push(line);
            }
        });
        Self { child, logs }
    }

    fn logs(&self) -> String {
        self.logs.lock().unwrap().join("\n")
    }

    /// 从「开始监听」日志取实际端口。
    async fn addr(&self) -> std::net::SocketAddr {
        let deadline = Instant::now() + Duration::from_secs(30);
        while Instant::now() < deadline {
            let found = self
                .logs
                .lock()
                .unwrap()
                .iter()
                .find(|line| line.contains("开始监听"))
                .and_then(|line| line.split("addr=").nth(1))
                .and_then(|addr| addr.trim().parse().ok());
            if let Some(addr) = found {
                return addr;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        panic!("30 秒内未开始监听：\n{}", self.logs());
    }

    fn terminate(&self) {
        let status = Command::new("kill")
            .args(["-TERM", &self.child.id().to_string()])
            .status()
            .unwrap();
        assert!(status.success());
    }

    /// 等待进程退出，超时返回 `None`。
    async fn wait(&mut self, timeout: Duration) -> Option<std::process::ExitStatus> {
        let deadline = Instant::now() + timeout;
        while Instant::now() < deadline {
            if let Some(status) = self.child.try_wait().unwrap() {
                return Some(status);
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        None
    }
}

struct SseClient {
    stream: tokio::net::TcpStream,
    buffer: String,
    /// 服务端结束了响应（分块结束标记或关闭连接）。
    ended: bool,
}

impl SseClient {
    async fn connect(addr: std::net::SocketAddr, token: &str, query: &str) -> Self {
        let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
        let request = format!(
            "GET /infra/sse/connect?token={token}{query} HTTP/1.1\r\nHost: {addr}\r\nAccept: text/event-stream\r\n\r\n"
        );
        stream.write_all(request.as_bytes()).await.unwrap();
        let mut client = Self {
            stream,
            buffer: String::new(),
            ended: false,
        };
        assert!(
            client.read_until("event: connected", 5000).await,
            "{}",
            client.buffer
        );
        client
    }

    async fn read_until(&mut self, needle: &str, millis: u64) -> bool {
        let deadline = tokio::time::Instant::now() + Duration::from_millis(millis);
        let mut chunk = [0u8; 4096];
        while !self.buffer.contains(needle) {
            let Some(remaining) = deadline.checked_duration_since(tokio::time::Instant::now())
            else {
                return false;
            };
            match tokio::time::timeout(remaining, self.stream.read(&mut chunk)).await {
                Ok(Ok(0)) | Ok(Err(_)) => {
                    self.ended = true;
                    return false;
                }
                Err(_) => return false,
                Ok(Ok(n)) => self.buffer.push_str(&String::from_utf8_lossy(&chunk[..n])),
            }
        }
        true
    }

    /// 读到响应结束（分块结束标记或连接关闭）。
    async fn read_to_end(&mut self, millis: u64) -> bool {
        if self.read_until("\r\n0\r\n\r\n", millis).await {
            self.ended = true;
        }
        self.ended
    }
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn sigterm_closes_sse_with_shutdown_and_exits() {
    let mut server = Server::start();
    let addr = server.addr().await;

    let app = TestApp::new().await;
    let fixture = Fixture::new("sse-stop");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustssestop", "pass1234", 0)
        .await;
    let tenant_header = tenant.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant_header.as_str())],
            &json!({"username": "rustssestop", "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    let token = body["data"]["accessToken"].as_str().unwrap().to_owned();

    // 两条活动连接：显式 clientId 与不带 clientId
    let mut named = SseClient::connect(addr, &token, "&clientId=stop-1").await;
    let mut anonymous = SseClient::connect(addr, &token, "").await;

    let started = Instant::now();
    server.terminate();
    let expected =
        r#"data: {"reason":"SHUTDOWN","reconnect":true,"message":"服务端停机，请重连其它节点"}"#;
    for client in [&mut named, &mut anonymous] {
        assert!(
            client.read_until(expected, 5000).await,
            "5 秒内未收到 SHUTDOWN：{}\n服务日志：\n{}",
            client.buffer,
            server.logs()
        );
        assert!(client.buffer.contains("event: close"), "{}", client.buffer);
        assert!(
            client.read_to_end(5000).await,
            "关闭事件后连接未结束：{}",
            client.buffer
        );
    }
    let status = server
        .wait(Duration::from_secs(10))
        .await
        .unwrap_or_else(|| panic!("SIGTERM 后 10 秒内未退出：\n{}", server.logs()));
    let elapsed = started.elapsed();
    assert!(status.success(), "{status:?}\n{}", server.logs());
    assert!(elapsed < Duration::from_secs(10), "{elapsed:?}");
    let logs = server.logs();
    assert!(logs.contains("收到 SIGTERM，开始优雅停机"), "{logs}");
    assert!(
        logs.contains("[shutdown] 已关闭 SSE 连接") && logs.contains("closed=2"),
        "{logs}"
    );
    eprintln!("SIGTERM 到进程退出 {elapsed:?}");

    fixture.cleanup(&app.db).await;
}
