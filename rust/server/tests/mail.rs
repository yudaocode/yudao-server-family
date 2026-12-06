//! 邮件账号、模板、日志与发送的真实 MySQL + Redis + SMTP 集成测试。
//!
//! SMTP 用本地 Mailpit（`axllent/mailpit`），三种模式各起一个容器：
//! - `YUDAO_TEST_MAILPIT_PLAIN=主机:SMTP端口,http://主机:API端口`：明文 + AUTH（`MP_SMTP_AUTH_ACCEPT_ANY`、
//!   `MP_SMTP_AUTH_ALLOW_INSECURE`）；
//! - `YUDAO_TEST_MAILPIT_STARTTLS=localhost:端口,API`：必须 STARTTLS（`MP_SMTP_REQUIRE_STARTTLS`）；
//! - `YUDAO_TEST_MAILPIT_TLS=localhost:端口,API`：隐式 TLS（`MP_SMTP_REQUIRE_TLS`）。
//!
//! 后两者的证书由本轮临时 CA 签发（SAN 含 `localhost`），测试进程用 `SSL_CERT_FILE` 指向该 CA。

mod common;

use std::time::Duration;

use axum::http::Method;
use common::{Fixture, TestApp, execute, query};
use serde_json::{Value as Json, json};

const MAIL_DOMAIN: &str = "rust-it-mail.example";
const CODE_PREFIX: &str = "rust-it-mail-";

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

async fn login(app: &TestApp, tenant_id: i64, username: &str, password: &str) -> Session {
    let tenant = tenant_id.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": username, "password": password}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    Session {
        tenant,
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    }
}

/// 一个 Mailpit 实例：SMTP 主机、端口与 HTTP API 地址。
struct Mailpit {
    host: String,
    port: u16,
    api: String,
}

fn mailpit(env: &str) -> Mailpit {
    let value = std::env::var(env).unwrap_or_else(|_| panic!("未设置 {env}，见本文件说明"));
    let (smtp, api) = value.split_once(',').expect("格式：主机:端口,http://API");
    let (host, port) = smtp.rsplit_once(':').expect("SMTP 地址需带端口");
    Mailpit {
        host: host.to_string(),
        port: port.parse().unwrap(),
        api: api.trim_end_matches('/').to_string(),
    }
}

impl Mailpit {
    /// 按 Message-ID（不含尖括号）找到收到的邮件，返回摘要与详情。
    async fn find(&self, message_id: &str) -> Option<(Json, Json)> {
        let id = message_id.trim_start_matches('<').trim_end_matches('>');
        let list: Json = get_json(&format!("{}/api/v1/messages?limit=500", self.api)).await;
        let summary = list["messages"]
            .as_array()
            .unwrap()
            .iter()
            .find(|m| m["MessageID"] == id)?
            .clone();
        let detail = get_json(&format!(
            "{}/api/v1/message/{}",
            self.api,
            summary["ID"].as_str().unwrap()
        ))
        .await;
        Some((summary, detail))
    }

    async fn count(&self) -> u64 {
        let list = get_json(&format!("{}/api/v1/messages?limit=1", self.api)).await;
        list["messages_count"].as_u64().unwrap()
    }
}

async fn get_json(url: &str) -> Json {
    let text = reqwest::get(url).await.unwrap().text().await.unwrap();
    serde_json::from_str(&text).unwrap()
}

fn addresses(list: &Json) -> Vec<String> {
    list.as_array()
        .unwrap()
        .iter()
        .map(|item| item["Address"].as_str().unwrap().to_string())
        .collect()
}

/// 清理本测试写入的账号、模板、日志（三张表都忽略租户）。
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

fn account_body(mail: &str, mailpit: &Mailpit, ssl: bool, starttls: bool) -> Json {
    json!({
        "mail": mail,
        "username": "rust-it-user",
        "password": "rust-it-placeholder",
        "host": mailpit.host,
        "port": mailpit.port,
        "sslEnable": ssl,
        "starttlsEnable": starttls,
        "timeout": 5000,
    })
}

async fn create_account(app: &TestApp, session: &Session, body: &Json) -> i64 {
    let created = app
        .post_json(
            "/admin-api/system/mail-account/create",
            &session.headers(),
            body,
        )
        .await;
    assert_eq!(created["code"], 0, "{created}");
    created["data"].as_i64().unwrap()
}

async fn create_template(
    app: &TestApp,
    session: &Session,
    code: &str,
    account_id: i64,
    status: i32,
) -> i64 {
    let created = app
        .post_json(
            "/admin-api/system/mail-template/create",
            &session.headers(),
            &json!({
                "name": format!("{code} 名称"),
                "code": code,
                "accountId": account_id,
                "nickname": "芋道测试",
                "title": "{name} 的 &lt;报告&gt; {name}",
                "content": "<p>你好 {name}，验证码 {code}</p><pre class=\"x\"><code class=\"y\">{code}</code></pre>",
                "status": status,
                "remark": "rust-it",
            }),
        )
        .await;
    assert_eq!(created["code"], 0, "{created}");
    created["data"].as_i64().unwrap()
}

async fn send(app: &TestApp, session: &Session, code: &str, body: Json) -> Json {
    let mut body = body;
    body["templateCode"] = json!(code);
    app.post_json(
        "/admin-api/system/mail-template/send-mail",
        &session.headers(),
        &body,
    )
    .await
}

fn default_send_body() -> Json {
    json!({
        "toMails": [format!("to1@{MAIL_DOMAIN}"), "bad", format!("to1@{MAIL_DOMAIN}")],
        "ccMails": [format!("cc1@{MAIL_DOMAIN}"), null],
        "bccMails": [format!("bcc1@{MAIL_DOMAIN}")],
        "templateParams": {"name": "芋艿", "code": "9527"},
    })
}

/// 发送是后台任务：轮询日志直到状态离开 INIT（0），最多 20 秒。
async fn wait_log(app: &TestApp, session: &Session, log_id: i64) -> Json {
    for _ in 0..200 {
        let body = app
            .get(
                &format!("/admin-api/system/mail-log/get?id={log_id}"),
                &session.headers(),
            )
            .await;
        assert_eq!(body["code"], 0, "{body}");
        if body["data"]["sendStatus"] != 0 {
            return body["data"].clone();
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    panic!("日志 {log_id} 20 秒内仍是 INIT");
}

async fn send_and_wait(app: &TestApp, session: &Session, code: &str, body: Json) -> (i64, Json) {
    let sent = send(app, session, code, body).await;
    assert_eq!(sent["code"], 0, "{sent}");
    let log_id = sent["data"].as_i64().unwrap();
    let log = wait_log(app, session, log_id).await;
    (log_id, log)
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL、YUDAO_TEST_REDIS_URL 与三个 Mailpit，见文件说明"]
async fn mail_account_template_log_and_send() {
    let plain = mailpit("YUDAO_TEST_MAILPIT_PLAIN");
    let starttls = mailpit("YUDAO_TEST_MAILPIT_STARTTLS");
    let tls = mailpit("YUDAO_TEST_MAILPIT_TLS");
    let app = TestApp::new().await;
    cleanup(&app).await;
    let fixture = Fixture::new("mail");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin_id = fixture
        .user(&app.db, tenant, "rustmladm", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, admin_id, role).await;
    let admin_mail = format!("rustmladm@{MAIL_DOMAIN}");
    execute(
        &app.db,
        "UPDATE system_users SET email = ? WHERE id = ?",
        vec![admin_mail.clone().into(), admin_id.into()],
    )
    .await;
    fixture
        .user(&app.db, tenant, "rustmlplain", "pass1234", 0)
        .await;
    let admin = login(&app, tenant, "rustmladm", "pass1234").await;
    let plain_user = login(&app, tenant, "rustmlplain", "pass1234").await;

    // ===== 账号：校验、创建、读取、分页、精简列表、无权限 =====
    let from_mail = format!("sender@{MAIL_DOMAIN}");
    let mut bad = account_body("bad", &plain, false, false);
    let body = app
        .post_json(
            "/admin-api/system/mail-account/create",
            &admin.headers(),
            &bad,
        )
        .await;
    assert_eq!(body["code"], 400);
    assert_eq!(body["msg"], "请求参数不正确:必须是 Email 格式");
    bad["mail"] = json!(from_mail);
    bad["timeout"] = json!(65536);
    let body = app
        .post_json(
            "/admin-api/system/mail-account/create",
            &admin.headers(),
            &bad,
        )
        .await;
    assert_eq!(body["msg"], "请求参数不正确:SMTP 读取超时不能大于 65535");
    let body = app
        .post_json(
            "/admin-api/system/mail-account/create",
            &plain_user.headers(),
            &account_body(&from_mail, &plain, false, false),
        )
        .await;
    assert_eq!(body["code"], 403, "{body}");

    let account_id = create_account(
        &app,
        &admin,
        &account_body(&from_mail, &plain, false, false),
    )
    .await;
    let got = app
        .get(
            &format!("/admin-api/system/mail-account/get?id={account_id}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(got["data"]["mail"], from_mail);
    assert_eq!(got["data"]["password"], "rust-it-placeholder");
    assert_eq!(got["data"]["port"], plain.port);
    assert_eq!(got["data"]["sslEnable"], false);
    assert!(got["data"]["createTime"].is_i64());
    let page = app
        .get(
            &format!(
                "/admin-api/system/mail-account/page?pageNo=1&pageSize=10&mail=sender%40{MAIL_DOMAIN}&username="
            ),
            &admin.headers(),
        )
        .await;
    assert_eq!(page["data"]["total"], 1, "{page}");
    // 精简列表只要求登录
    let simple = app
        .get(
            "/admin-api/system/mail-account/simple-list",
            &plain_user.headers(),
        )
        .await;
    assert!(
        simple["data"]
            .as_array()
            .unwrap()
            .iter()
            .any(|a| a["id"] == account_id && a["mail"] == from_mail),
        "{simple}"
    );

    // ===== 模板：参数解析、编码唯一、精简列表只含开启 =====
    let code = format!("{CODE_PREFIX}t1");
    let template_id = create_template(&app, &admin, &code, account_id, 0).await;
    let got = app
        .get(
            &format!("/admin-api/system/mail-template/get?id={template_id}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(got["data"]["params"], json!(["name", "name", "code"]));
    assert_eq!(got["data"]["accountId"], account_id);
    let duplicate = app
        .post_json(
            "/admin-api/system/mail-template/create",
            &admin.headers(),
            &json!({"name": "x", "code": code, "accountId": account_id, "title": "t", "content": "c", "status": 0}),
        )
        .await;
    assert_eq!(duplicate["code"], 1_002_024_001);
    assert_eq!(
        duplicate["msg"],
        format!("邮件模版 code({CODE_PREFIX}t1) 已存在")
    );
    let missing = app
        .post_json(
            "/admin-api/system/mail-template/create",
            &admin.headers(),
            &json!({"name": "x", "code": "y", "accountId": account_id, "title": "", "content": "c", "status": 0}),
        )
        .await;
    assert_eq!(missing["msg"], "请求参数不正确:标题不能为空");
    let disabled_code = format!("{CODE_PREFIX}off");
    let disabled_id = create_template(&app, &admin, &disabled_code, account_id, 1).await;
    let simple = app
        .get(
            "/admin-api/system/mail-template/simple-list",
            &plain_user.headers(),
        )
        .await;
    let simple_ids: Vec<i64> = simple["data"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["id"].as_i64().unwrap())
        .collect();
    assert!(simple_ids.contains(&template_id));
    assert!(!simple_ids.contains(&disabled_id));
    let page = app
        .get(
            &format!(
                "/admin-api/system/mail-template/page?pageNo=1&pageSize=10&code={CODE_PREFIX}&accountId={account_id}&status=1"
            ),
            &admin.headers(),
        )
        .await;
    assert_eq!(page["data"]["total"], 1, "{page}");
    assert_eq!(page["data"]["list"][0]["code"], disabled_code);

    // 账号被模板引用时不能删除（单个与批量）
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/mail-account/delete?id={account_id}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 1_002_023_001);
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/mail-account/delete-list?ids={account_id}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 1_002_023_001);

    // ===== 发送：校验 =====
    let body = send(
        &app,
        &admin,
        &code,
        json!({"toMails": [format!("to1@{MAIL_DOMAIN}")], "templateParams": {"name": "x"}}),
    )
    .await;
    assert_eq!(body["code"], 1_002_025_000);
    assert_eq!(body["msg"], "模板参数(code)缺失");
    let body = send(
        &app,
        &admin,
        &format!("{CODE_PREFIX}none"),
        default_send_body(),
    )
    .await;
    assert_eq!(body["code"], 1_002_024_000);
    let body = app
        .post_json(
            "/admin-api/system/mail-template/send-mail",
            &admin.headers(),
            &json!({"toMails": [], "templateCode": code}),
        )
        .await;
    assert_eq!(body["msg"], "请求参数不正确:接收邮箱不能为空");
    // 管理员没有邮箱、收件人全部不合法时报「邮箱不存在」，且不写日志
    execute(
        &app.db,
        "UPDATE system_users SET email = '' WHERE id = ?",
        vec![admin_id.into()],
    )
    .await;
    let body = send(
        &app,
        &admin,
        &code,
        json!({"toMails": ["bad", null], "templateParams": {"name": "x", "code": "1"}}),
    )
    .await;
    assert_eq!(body["code"], 1_002_025_001);
    execute(
        &app.db,
        "UPDATE system_users SET email = ? WHERE id = ?",
        vec![admin_mail.clone().into(), admin_id.into()],
    )
    .await;
    let logs = query(
        &app.db,
        "SELECT COUNT(*) AS c FROM system_mail_log WHERE template_code = ?",
        vec![code.clone().into()],
    )
    .await;
    assert_eq!(logs[0].try_get::<i64>("", "c").unwrap(), 0);
    let body = send(&app, &plain_user, &code, default_send_body()).await;
    assert_eq!(body["code"], 403);

    // ===== 发送：明文 + AUTH，成功 =====
    let (log_id, log) = send_and_wait(&app, &admin, &code, default_send_body()).await;
    assert_eq!(log["sendStatus"], 10, "{log}");
    let to1 = format!("to1@{MAIL_DOMAIN}");
    assert_eq!(log["toMails"], json!([admin_mail, to1]));
    assert_eq!(log["ccMails"], json!([format!("cc1@{MAIL_DOMAIN}")]));
    assert_eq!(log["bccMails"], json!([format!("bcc1@{MAIL_DOMAIN}")]));
    assert_eq!(log["userId"], admin_id);
    assert_eq!(log["userType"], 2);
    assert_eq!(log["accountId"], account_id);
    assert_eq!(log["fromMail"], from_mail);
    assert_eq!(log["templateId"], template_id);
    assert_eq!(log["templateNickname"], "芋道测试");
    // 日志保存模板原始标题（Java 现状），正文是格式化后的 HTML
    assert_eq!(log["templateTitle"], "{name} 的 &lt;报告&gt; {name}");
    let html = "<p>你好 芋艿，验证码 9527</p><div><code>9527</code></div>";
    assert_eq!(log["templateContent"], html);
    assert_eq!(
        log["templateParams"],
        json!({"code": "9527", "name": "芋艿"})
    );
    assert!(log["sendTime"].is_i64());
    assert!(log["sendException"].is_null());
    let message_id = log["sendMessageId"].as_str().unwrap().to_string();
    assert!(
        message_id.starts_with('<') && message_id.ends_with(&format!("@{MAIL_DOMAIN}>")),
        "{message_id}"
    );
    let (summary, detail) = plain.find(&message_id).await.expect("Mailpit 没有收到邮件");
    assert_eq!(summary["Subject"], "芋艿 的 <报告> 芋艿");
    assert_eq!(summary["From"]["Name"], "芋道测试");
    assert_eq!(summary["From"]["Address"], from_mail);
    assert_eq!(
        addresses(&summary["To"]),
        vec![admin_mail.clone(), to1.clone()]
    );
    assert_eq!(
        addresses(&summary["Cc"]),
        vec![format!("cc1@{MAIL_DOMAIN}")]
    );
    assert_eq!(
        addresses(&summary["Bcc"]),
        vec![format!("bcc1@{MAIL_DOMAIN}")]
    );
    assert_eq!(detail["HTML"].as_str().unwrap().trim_end(), html);
    // 密送地址不出现在邮件头里
    let raw = reqwest::get(format!(
        "{}/api/v1/message/{}/raw",
        plain.api,
        summary["ID"].as_str().unwrap()
    ))
    .await
    .unwrap()
    .text()
    .await
    .unwrap();
    // Mailpit 存档时会在最前面补一行 Bcc 头（位于它自己的 Return-Path/Received 之前），
    // 客户端发出的头从 From 开始，其中不能有密送地址
    let sent_part = &raw[raw.find("\r\nFrom: ").expect("缺少 From 头")..];
    assert!(!sent_part.contains("bcc1@"), "{raw}");

    // 日志分页：toMail 精确匹配逗号列表中的一项
    let page = app
        .get(
            &format!(
                "/admin-api/system/mail-log/page?pageNo=1&pageSize=10&toMail={}&sendStatus=10&templateId={template_id}",
                common::encode(&to1)
            ),
            &admin.headers(),
        )
        .await;
    assert_eq!(page["data"]["total"], 1, "{page}");
    assert_eq!(page["data"]["list"][0]["id"], log_id);
    let page = app
        .get(
            &format!(
                "/admin-api/system/mail-log/page?pageNo=1&pageSize=10&toMail=to1&templateId={template_id}"
            ),
            &admin.headers(),
        )
        .await;
    assert_eq!(page["data"]["total"], 0, "{page}");
    let body = app
        .get(
            "/admin-api/system/mail-log/page?pageNo=1&pageSize=10",
            &plain_user.headers(),
        )
        .await;
    assert_eq!(body["code"], 403);

    // ===== 模板关闭：只写 IGNORE 日志，不发送 =====
    let before = plain.count().await;
    let sent = send(&app, &admin, &disabled_code, default_send_body()).await;
    assert_eq!(sent["code"], 0, "{sent}");
    let ignored = app
        .get(
            &format!(
                "/admin-api/system/mail-log/get?id={}",
                sent["data"].as_i64().unwrap()
            ),
            &admin.headers(),
        )
        .await;
    assert_eq!(ignored["data"]["sendStatus"], 30);
    tokio::time::sleep(Duration::from_millis(500)).await;
    assert_eq!(plain.count().await, before);

    // ===== 连接失败：日志为 FAILURE 并记录原因 =====
    let mut update = account_body(&from_mail, &plain, false, false);
    update["id"] = json!(account_id);
    update["port"] = json!(1);
    let body = app
        .send(
            Method::PUT,
            "/admin-api/system/mail-account/update",
            &admin.headers(),
            Some(&update),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let (_, log) = send_and_wait(&app, &admin, &code, default_send_body()).await;
    assert_eq!(log["sendStatus"], 20, "{log}");
    assert!(log["sendMessageId"].is_null());
    let reason = log["sendException"].as_str().unwrap();
    assert!(!reason.is_empty());
    assert!(!reason.contains("rust-it-placeholder"), "{reason}");

    // ===== STARTTLS：服务端强制 STARTTLS，开启时升级成功，关闭时被拒（530）=====
    // ===== 隐式 TLS：开启 SSL 时成功；明文连 TLS 端口收不到问候，按账号超时 5 秒失败 =====
    for (mailpit, ssl, starttls, expect) in [
        (&starttls, false, true, None),
        (&starttls, false, false, Some("530")),
        (&tls, true, false, None),
        (&tls, false, false, Some("超时（5000 毫秒）")),
    ] {
        let mut update = account_body(&from_mail, mailpit, ssl, starttls);
        update["id"] = json!(account_id);
        let body = app
            .send(
                Method::PUT,
                "/admin-api/system/mail-account/update",
                &admin.headers(),
                Some(&update),
            )
            .await;
        assert_eq!(body["code"], 0, "{body}");
        let (_, log) = send_and_wait(&app, &admin, &code, default_send_body()).await;
        let label = format!(
            "{}:{} ssl={ssl} starttls={starttls}",
            mailpit.host, mailpit.port
        );
        match expect {
            None => {
                assert_eq!(log["sendStatus"], 10, "{label}: {log}");
                let message_id = log["sendMessageId"].as_str().unwrap();
                let (summary, _) = mailpit
                    .find(message_id)
                    .await
                    .unwrap_or_else(|| panic!("{label}: Mailpit 没有收到邮件"));
                assert_eq!(summary["Subject"], "芋艿 的 <报告> 芋艿");
            }
            Some(reason) => {
                assert_eq!(log["sendStatus"], 20, "{label}: {log}");
                let actual = log["sendException"].as_str().unwrap();
                assert!(actual.contains(reason), "{label}: {actual}");
            }
        }
    }

    // ===== 删除：先删模板，账号即可删除；批量删除不校验存在 =====
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/mail-template/delete-list?ids={template_id},{disabled_id}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/mail-template/delete?id={template_id}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 1_002_024_000);
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/mail-account/delete?id={account_id}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let got = app
        .get(
            &format!("/admin-api/system/mail-account/get?id={account_id}"),
            &admin.headers(),
        )
        .await;
    assert!(got["data"].is_null());
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/mail-account/delete?id={account_id}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 1_002_023_000);

    cleanup(&app).await;
    fixture.cleanup(&app.db).await;
}
