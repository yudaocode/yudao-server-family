//! SMTP 失败原因脱敏：服务端回复原文不进入 `send_exception`，也不进入运行日志（含 TRACE 级）。
//!
//! 测试进程内起若干脚本化的本地 SMTP 服务，各自在问候、AUTH、MAIL FROM、RCPT TO、DATA、QUIT
//! 的回复里带上本轮随机标记，或回复无法解析的应答；断言日志表只记录「阶段 + 应答码 + 归一化原因」，
//! 捕获到的全部运行日志里没有标记。另有一个服务正常收下邮件、QUIT 时报错，断言发送成功。
//! 单独成一个测试二进制，以便安装全局 TRACE 日志订阅者。

mod common;

use std::io::Write;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use common::{Fixture, TestApp, execute};
use serde_json::{Value as Json, json};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::net::TcpListener;

const MAIL_DOMAIN: &str = "rust-it-mailredact.example";
const CODE_PREFIX: &str = "rust-it-mailredact-";

#[derive(Clone, Default)]
struct Buffer(Arc<Mutex<Vec<u8>>>);

impl Write for Buffer {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(buf);
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl<'a> tracing_subscriber::fmt::MakeWriter<'a> for Buffer {
    type Writer = Buffer;
    fn make_writer(&'a self) -> Self::Writer {
        self.clone()
    }
}

/// 脚本化 SMTP 服务在哪一步失败。
#[derive(Clone, Copy, Debug)]
enum Fault {
    /// 问候即拒绝（554）
    Greeting,
    /// EHLO 回复无法解析
    Garbage,
    /// 声明 AUTH，认证被拒（535）
    Auth,
    /// MAIL FROM 被拒（550）
    MailFrom,
    /// RCPT TO 暂时拒绝（451）
    Rcpt,
    /// 正文提交后被拒（554）
    Data,
    /// 邮件已收下，QUIT 回复错误
    Quit,
}

/// 起一个只服务一次连接的脚本化 SMTP，返回端口；`received` 收集 DATA 正文。
async fn scripted_smtp(fault: Fault, marker: String, received: Arc<Mutex<Vec<String>>>) -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    tokio::spawn(async move {
        let (stream, _) = listener.accept().await.unwrap();
        let (read, mut write) = stream.into_split();
        let mut lines = BufReader::new(read).lines();
        let greeting = match fault {
            Fault::Greeting => format!("554 5.7.1 {marker}-greeting go away"),
            _ => format!("220 {marker}-host ESMTP ready"),
        };
        write.write_all(crlf(greeting).as_bytes()).await.unwrap();
        if matches!(fault, Fault::Greeting) {
            let _ = lines.next_line().await;
            return;
        }
        let mut in_data = false;
        let mut body = String::new();
        while let Ok(Some(line)) = lines.next_line().await {
            if in_data {
                if line == "." {
                    in_data = false;
                    received.lock().unwrap().push(std::mem::take(&mut body));
                    let text = match fault {
                        Fault::Data => format!("554 5.6.0 {marker}-data rejected"),
                        _ => format!("250 2.0.0 {marker}-queued"),
                    };
                    write.write_all(crlf(text).as_bytes()).await.unwrap();
                } else {
                    body.push_str(&line);
                    body.push('\n');
                }
                continue;
            }
            let verb = line
                .split_whitespace()
                .next()
                .unwrap_or_default()
                .to_ascii_uppercase();
            let text = match verb.as_str() {
                "EHLO" | "HELO" => match fault {
                    Fault::Garbage => format!("XYZ {marker}-garbage"),
                    Fault::Auth => format!("250-{marker}-host\r\n250 AUTH PLAIN LOGIN"),
                    _ => format!("250 {marker}-host"),
                },
                "AUTH" => format!("535 5.7.8 {marker}-auth credentials rejected"),
                "MAIL" => match fault {
                    Fault::MailFrom => format!("550 5.7.1 {marker}-mail sender denied"),
                    _ => format!("250 2.1.0 {marker}-sender ok"),
                },
                "RCPT" => match fault {
                    Fault::Rcpt => format!("451 4.3.0 {marker}-rcpt try later"),
                    _ => format!("250 2.1.5 {marker}-rcpt ok"),
                },
                "DATA" => {
                    in_data = true;
                    format!("354 {marker}-go ahead")
                }
                "QUIT" => {
                    let text = match fault {
                        Fault::Quit => format!("554 {marker}-quit refused"),
                        _ => format!("221 {marker}-bye"),
                    };
                    let _ = write.write_all(crlf(text).as_bytes()).await;
                    return;
                }
                "RSET" | "NOOP" => format!("250 {marker}-ok"),
                _ => format!("502 {marker}-unknown"),
            };
            if write.write_all(crlf(text).as_bytes()).await.is_err() {
                return;
            }
        }
    });
    port
}

fn crlf(text: String) -> String {
    format!("{text}\r\n")
}

struct Session {
    tenant: String,
    auth: String,
}

impl Session {
    fn headers(&self) -> [(&str, &str); 2] {
        [
            ("tenant-id", self.tenant.as_str()),
            ("Authorization", self.auth.as_str()),
        ]
    }
}

async fn cleanup(app: &TestApp) {
    let pattern = format!("%@{MAIL_DOMAIN}");
    execute(
        &app.db,
        "DELETE FROM system_mail_log WHERE from_mail LIKE ? OR template_code LIKE ?",
        vec![pattern.clone().into(), format!("{CODE_PREFIX}%").into()],
    )
    .await;
    execute(
        &app.db,
        "DELETE FROM system_mail_template WHERE code LIKE ?",
        vec![format!("{CODE_PREFIX}%").into()],
    )
    .await;
    execute(
        &app.db,
        "DELETE FROM system_mail_account WHERE mail LIKE ?",
        vec![pattern.into()],
    )
    .await;
}

/// 建账号与模板、发送，等待后台任务回写，返回日志。
async fn send_once(app: &TestApp, admin: &Session, index: usize, port: u16) -> Json {
    let account = app
        .post_json(
            "/admin-api/system/mail-account/create",
            &admin.headers(),
            &json!({
                "mail": format!("sender{index}@{MAIL_DOMAIN}"),
                "username": "rust-it-user",
                "password": "rust-it-placeholder",
                "host": "127.0.0.1",
                "port": port,
                "sslEnable": false,
                "starttlsEnable": false,
                "timeout": 5000,
            }),
        )
        .await;
    assert_eq!(account["code"], 0, "{account}");
    let code = format!("{CODE_PREFIX}{index}");
    let template = app
        .post_json(
            "/admin-api/system/mail-template/create",
            &admin.headers(),
            &json!({
                "name": code, "code": code, "accountId": account["data"], "nickname": "脱敏测试",
                "title": "标题 {name}", "content": "<p>你好 {name}</p>", "status": 0,
            }),
        )
        .await;
    assert_eq!(template["code"], 0, "{template}");
    let sent = app
        .post_json(
            "/admin-api/system/mail-template/send-mail",
            &admin.headers(),
            &json!({
                "toMails": [format!("to@{MAIL_DOMAIN}")],
                "templateCode": code,
                "templateParams": {"name": "芋艿"},
            }),
        )
        .await;
    assert_eq!(sent["code"], 0, "{sent}");
    let log_id = sent["data"].as_i64().unwrap();
    for _ in 0..150 {
        let log = app
            .get(
                &format!("/admin-api/system/mail-log/get?id={log_id}"),
                &admin.headers(),
            )
            .await;
        if log["data"]["sendStatus"] != 0 {
            return log["data"].clone();
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    panic!("邮件日志 {log_id} 15 秒内仍是 INIT");
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn smtp_replies_never_reach_send_exception_or_logs() {
    let buffer = Buffer::default();
    tracing_subscriber::fmt()
        .with_max_level(tracing::Level::TRACE)
        .with_ansi(false)
        .with_writer(buffer.clone())
        .init();
    let app = TestApp::new().await;
    cleanup(&app).await;
    let fixture = Fixture::new("mailredact");
    fixture.cleanup(&app.db).await;
    let tenant_id = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin_id = fixture
        .user(&app.db, tenant_id, "rustmailredact", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant_id, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant_id, admin_id, role).await;
    let tenant = tenant_id.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": "rustmailredact", "password": "pass1234"}),
        )
        .await;
    let admin = Session {
        tenant,
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    };

    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let marker = format!("LEAKMARK{nanos}x{}", std::process::id());
    let received = Arc::new(Mutex::new(Vec::new()));
    let cases = [
        (
            Fault::Greeting,
            Some("SMTP 连接失败：服务器永久拒绝，应答码 554"),
        ),
        (Fault::Garbage, Some("SMTP 连接失败：服务器应答无法解析")),
        (
            Fault::Auth,
            Some("SMTP 认证失败：服务器永久拒绝，应答码 535"),
        ),
        (
            Fault::MailFrom,
            Some("SMTP 投递失败：服务器永久拒绝，应答码 550"),
        ),
        (
            Fault::Rcpt,
            Some("SMTP 投递失败：服务器暂时拒绝，应答码 451"),
        ),
        (
            Fault::Data,
            Some("SMTP 投递失败：服务器永久拒绝，应答码 554"),
        ),
        (Fault::Quit, None),
    ];
    for (index, (fault, expected)) in cases.into_iter().enumerate() {
        let port = scripted_smtp(fault, marker.clone(), received.clone()).await;
        let log = send_once(&app, &admin, index, port).await;
        match expected {
            Some(expected) => {
                assert_eq!(log["sendStatus"], 20, "{fault:?}: {log}");
                assert_eq!(log["sendException"], expected, "{fault:?}");
                assert!(log["sendMessageId"].is_null(), "{fault:?}");
            }
            None => {
                // 邮件已被接受：QUIT 失败不影响结果
                assert_eq!(log["sendStatus"], 10, "{fault:?}: {log}");
                assert!(log["sendException"].is_null());
                assert!(log["sendMessageId"].as_str().unwrap().starts_with('<'));
            }
        }
        assert!(
            !log.to_string().contains(&marker),
            "{fault:?}: 日志表含服务端回复原文"
        );
    }
    // 正常投递的两封（DATA 被拒的那封正文同样已送达脚本服务）都带完整正文
    let bodies = received.lock().unwrap().clone();
    assert_eq!(bodies.len(), 2, "{bodies:?}");
    assert!(bodies.iter().all(|body| body.contains("Subject:")));
    // 让后台任务的日志全部落到缓冲区
    tokio::time::sleep(Duration::from_millis(300)).await;
    let logs = String::from_utf8(buffer.0.lock().unwrap().clone()).unwrap();
    assert!(logs.contains("[doSendMail] 发送失败"), "应记录发送失败日志");
    assert!(logs.contains("SMTP QUIT 失败"), "QUIT 失败应有调试日志");
    assert!(
        !logs.contains(&marker),
        "运行日志含服务端回复原文：{}",
        logs.lines()
            .filter(|line| line.contains(&marker))
            .take(3)
            .collect::<Vec<_>>()
            .join("\n")
    );

    cleanup(&app).await;
    fixture.cleanup(&app.db).await;
}
