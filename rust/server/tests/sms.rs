//! 短信渠道、模板、日志、发送、回调与验证码的真实 MySQL + Redis 集成测试。
//!
//! 五个渠道的接口用本文件里的本地 HTTP 服务代替（`SystemConfig::sms_api_base_override`，请求头与签名不变）。
//! 本地服务按各家文档的规则用收到的请求独立重算签名：签名对不上时按渠道的错误格式返回，所以发送成功即
//! 说明线上格式（`Host` 头、查询串、请求体、日期头）与签名一致。真实云厂商账号未参与。

mod common;

use std::collections::HashMap;
use std::io::Cursor;
use std::net::SocketAddr;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::State;
use axum::http::{HeaderMap, Method, StatusCode, Uri, header};
use axum::response::IntoResponse;
use base64::Engine;
use base64::engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD};
use calamine::{Data, Reader};
use chrono::TimeDelta;
use common::{Fixture, TestApp, execute, query};
use futures_util::StreamExt;
use hmac::{Hmac, KeyInit, Mac};
use sea_orm::{
    ConnectionTrait, DatabaseConnection, DatabaseTransaction, Statement, TransactionTrait,
};
use serde_json::{Value as Json, json};
use sha2::{Digest, Sha256};

const REMARK: &str = "rust-it-sms";
const CODE_PREFIX: &str = "rust-it-sms-";
/// 本测试用到的手机号（`system_sms_code`、`system_sms_log` 按手机号清理）。
const ADMIN_MOBILE: &str = "13912345601";
const DISABLED_MOBILE: &str = "13912345602";
const SEND_MOBILE: &str = "13912345603";
const LIMIT_MOBILES: [&str; 5] = [
    "13912345611",
    "13912345612",
    "13912345613",
    "13912345614",
    "13912345615",
];
const QINIU_BROKEN_MOBILE: &str = "13912345699";
/// 本地渠道服务收到这个号码的发送请求时，等测试放行后再应答（模拟回执早于发送结果回写）。
const DELAY_MOBILE: &str = "13912345696";
const DELAY_MOBILE2: &str = "13912345694";
/// 本地渠道服务收到这个号码的发送请求时中断连接（传输失败）。
const TRANSPORT_MOBILE: &str = "13912345697";

const ALIYUN_KEY: &str = "LTAIrustit";
const ALIYUN_SECRET: &str = "ali-secret";
const TENCENT_ID: &str = "AKIDrustit";
const TENCENT_SECRET: &str = "tc-secret";
const HUAWEI_KEY: &str = "hwAppKey";
const HUAWEI_SECRET: &str = "hw-secret";
const QINIU_KEY: &str = "qnAccess";
const QINIU_SECRET: &str = "qn-secret";
const DING_TOKEN: &str = "rust-it-token";
const DING_SECRET: &str = "SECrustit";

// ========== 本地渠道服务 ==========

#[derive(Debug, Clone)]
struct Captured {
    host: String,
    method: String,
    path: String,
    query: String,
    headers: HeaderMap,
    body: String,
}

#[derive(Clone, Default)]
struct MockState {
    captured: Arc<Mutex<Vec<Captured>>>,
    /// 钉钉 access_token → 加签密钥（含种子渠道 4，验证码短信走它）
    ding_secrets: Arc<Mutex<HashMap<String, String>>>,
    counter: Arc<Mutex<u64>>,
    /// 放行 [`DELAY_MOBILE`] 的请求
    release: Arc<tokio::sync::Notify>,
}

impl MockState {
    fn next(&self, prefix: &str) -> String {
        let mut counter = self.counter.lock().unwrap();
        *counter += 1;
        format!("{prefix}-{}", *counter)
    }

    fn captured(&self) -> Vec<Captured> {
        self.captured.lock().unwrap().clone()
    }
}

fn hmac256(key: &[u8], data: &str) -> Vec<u8> {
    let mut mac = <Hmac<Sha256> as KeyInit>::new_from_slice(key).unwrap();
    mac.update(data.as_bytes());
    mac.finalize().into_bytes().to_vec()
}

fn sha256_hex(data: &str) -> String {
    hex::encode(Sha256::digest(data.as_bytes()))
}

fn header_str<'a>(headers: &'a HeaderMap, name: &str) -> &'a str {
    headers
        .get(name)
        .and_then(|value| value.to_str().ok())
        .unwrap_or_default()
}

/// 解析 `Algorithm k1=v1, k2=v2` 形式的 Authorization。
fn auth_fields(authorization: &str) -> HashMap<String, String> {
    let (_, rest) = authorization.split_once(' ').unwrap_or_default();
    rest.split(", ")
        .filter_map(|part| part.split_once('='))
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect()
}

fn query_map(query: &str) -> HashMap<String, String> {
    form_urlencoded::parse(query.as_bytes())
        .into_owned()
        .collect()
}

async fn mock_handler(
    State(state): State<MockState>,
    method: Method,
    uri: Uri,
    headers: HeaderMap,
    body: String,
) -> axum::response::Response {
    let captured = Captured {
        host: header_str(&headers, "host").to_string(),
        method: method.to_string(),
        path: uri.path().to_string(),
        query: uri.query().unwrap_or_default().to_string(),
        headers: headers.clone(),
        body: body.clone(),
    };
    state.captured.lock().unwrap().push(captured.clone());
    let carries = |mobile: &str| captured.query.contains(mobile) || captured.body.contains(mobile);
    if carries(TRANSPORT_MOBILE) {
        // 不写应答就中断连接
        panic!("本地渠道服务按测试设计中断连接");
    }
    if carries(DELAY_MOBILE) || carries(DELAY_MOBILE2) {
        state.release.notified().await;
    }
    let response = match captured.host.as_str() {
        "dysmsapi.aliyuncs.com" => aliyun(&state, &captured),
        "sms.tencentcloudapi.com" => tencent(&state, &captured),
        "smsapi.cn-north-4.myhuaweicloud.com:443" => huawei(&state, &captured),
        "sms.qiniuapi.com" => {
            if captured.body.contains(QINIU_BROKEN_MOBILE) {
                // 网关错误页回显了请求参数：不能原样进日志
                return (
                    StatusCode::BAD_GATEWAY,
                    format!("<html>bad gateway {}</html>", captured.body),
                )
                    .into_response();
            }
            qiniu(&state, &captured)
        }
        _ if captured.path == "/robot/send" => ding_talk(&state, &captured),
        other => json!({"error": format!("unexpected host {other}")}),
    };
    axum::Json(response).into_response()
}

/// 阿里云 ACS3：按收到的查询串与签名头重算。
fn aliyun(state: &MockState, request: &Captured) -> Json {
    let fields = auth_fields(header_str(&request.headers, "authorization"));
    let signed_headers = fields.get("SignedHeaders").cloned().unwrap_or_default();
    let canonical_headers: String = signed_headers
        .split(';')
        .map(|name| format!("{name}:{}\n", header_str(&request.headers, name).trim()))
        .collect();
    let payload_hash = header_str(&request.headers, "x-acs-content-sha256");
    let canonical = format!(
        "POST\n/\n{}\n{canonical_headers}\n{signed_headers}\n{payload_hash}",
        request.query
    );
    let expected = hex::encode(hmac256(
        ALIYUN_SECRET.as_bytes(),
        &format!("ACS3-HMAC-SHA256\n{}", sha256_hex(&canonical)),
    ));
    if fields.get("Credential").map(String::as_str) != Some(ALIYUN_KEY)
        || fields.get("Signature") != Some(&expected)
        || payload_hash != sha256_hex(&request.body)
    {
        return json!({"Code": "SignatureDoesNotMatch", "Message": "Specified signature is not matched with our calculation.", "RequestId": "ali-req-bad"});
    }
    let query = query_map(&request.query);
    match header_str(&request.headers, "x-acs-action") {
        "SendSms" => json!({
            "Code": "OK", "Message": "OK",
            "BizId": if request.query.contains(DELAY_MOBILE) {
                "ali-biz-early".to_string()
            } else if request.query.contains(DELAY_MOBILE2) {
                "ali-biz-early2".to_string()
            } else {
                state.next("ali-biz")
            },
            "RequestId": state.next("ali-req"),
        }),
        "GetSmsTemplate" => {
            let code = query.get("TemplateCode").cloned().unwrap_or_default();
            let status = match code.as_str() {
                "SMS_OK" => 1,
                "SMS_CHECKING" => 0,
                "SMS_FAIL" => 2,
                _ => {
                    return json!({"Code": "isv.SMS_TEMPLATE_ILLEGAL", "Message": "模板不存在"});
                }
            };
            json!({
                "Code": "OK", "TemplateCode": code, "TemplateContent": "您的验证码{code}",
                "TemplateStatus": status, "Reason": "签名不合规",
            })
        }
        other => json!({"Code": "InvalidAction", "Message": other}),
    }
}

/// 腾讯云 TC3：按收到的请求体与时间戳重算。
fn tencent(state: &MockState, request: &Captured) -> Json {
    let timestamp: i64 = header_str(&request.headers, "x-tc-timestamp")
        .parse()
        .unwrap_or_default();
    let date = chrono::DateTime::from_timestamp(timestamp, 0)
        .unwrap()
        .format("%Y-%m-%d")
        .to_string();
    let action = header_str(&request.headers, "x-tc-action");
    let canonical = format!(
        "POST\n/\n\ncontent-type:{}\nhost:{}\nx-tc-action:{}\n\ncontent-type;host;x-tc-action\n{}",
        header_str(&request.headers, "content-type"),
        request.host,
        action.to_lowercase(),
        sha256_hex(&request.body)
    );
    let scope = format!("{date}/sms/tc3_request");
    let string_to_sign = format!(
        "TC3-HMAC-SHA256\n{timestamp}\n{scope}\n{}",
        sha256_hex(&canonical)
    );
    let key = hmac256(
        &hmac256(
            &hmac256(format!("TC3{TENCENT_SECRET}").as_bytes(), &date),
            "sms",
        ),
        "tc3_request",
    );
    let expected = format!(
        "TC3-HMAC-SHA256 Credential={TENCENT_ID}/{scope}, SignedHeaders=content-type;host;x-tc-action, Signature={}",
        hex::encode(hmac256(&key, &string_to_sign))
    );
    if header_str(&request.headers, "authorization") != expected {
        return json!({"Response": {"Error": {"Code": "AuthFailure.SignatureFailure", "Message": "签名不正确"}, "RequestId": "tc-req-bad"}});
    }
    match action {
        "SendSms" => json!({"Response": {
            "SendStatusSet": [{
                "SerialNo": if request.body.contains(DELAY_MOBILE) {
                    "tc-serial-early".to_string()
                } else if request.body.contains(DELAY_MOBILE2) {
                    "tc-serial-early2".to_string()
                } else {
                    state.next("tc-serial")
                },
                "Code": "Ok", "Message": "send success",
            }],
            "RequestId": state.next("tc-req"),
        }}),
        "DescribeSmsTemplateList" => json!({"Response": {
            "DescribeTemplateStatusSet": [{"TemplateContent": "您的验证码{1}", "StatusCode": 0, "ReviewReply": ""}],
            "RequestId": state.next("tc-req"),
        }}),
        other => json!({"Response": {"Error": {"Code": "InvalidAction", "Message": other}}}),
    }
}

/// 华为云 SDK-HMAC-SHA256：签名用的 URI 末尾带 `/`。
fn huawei(state: &MockState, request: &Captured) -> Json {
    let date = header_str(&request.headers, "x-sdk-date");
    let canonical = format!(
        "POST\n{}/\n\ncontent-type:{}\nhost:{}\nx-sdk-date:{date}\n\ncontent-type;host;x-sdk-date\n{}",
        request.path,
        header_str(&request.headers, "content-type"),
        request.host,
        sha256_hex(&request.body)
    );
    let expected = format!(
        "SDK-HMAC-SHA256 Access={HUAWEI_KEY}, SignedHeaders=content-type;host;x-sdk-date, Signature={}",
        hex::encode(hmac256(
            HUAWEI_SECRET.as_bytes(),
            &format!("SDK-HMAC-SHA256\n{date}\n{}", sha256_hex(&canonical))
        ))
    );
    if header_str(&request.headers, "authorization") != expected {
        return json!({"code": "E000101", "description": "Authentication failed."});
    }
    json!({
        "code": "000000", "description": "Success",
        "result": [{"smsMsgId": state.next("hw-msg"), "status": "000000", "originTo": "+86"}],
    })
}

/// 七牛 HMAC-SHA1（URL 安全 Base64，无填充）。
fn qiniu(state: &MockState, request: &Captured) -> Json {
    let data = format!(
        "{} {}\nHost: {}\nContent-Type: {}\nX-Qiniu-Date: {}\n\n{}",
        request.method,
        request.path,
        request.host,
        header_str(&request.headers, "content-type"),
        header_str(&request.headers, "x-qiniu-date"),
        request.body
    );
    let mut mac = <Hmac<sha1::Sha1> as KeyInit>::new_from_slice(QINIU_SECRET.as_bytes()).unwrap();
    mac.update(data.as_bytes());
    let expected = format!(
        "Qiniu {QINIU_KEY}:{}",
        URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
    );
    if header_str(&request.headers, "authorization") != expected {
        return json!({"error": "BadToken", "message": "bad token", "request_id": "qn-req-bad"});
    }
    if request.method == "GET" {
        let id = request.path.trim_start_matches("/v1/template/");
        return json!({"id": id, "template": "您的验证码${code}", "audit_status": "passed", "reject_reason": ""});
    }
    json!({"message_id": state.next("qn-msg")})
}

/// 钉钉机器人加签：`sign = Base64(HmacSHA256(secret, timestamp + "\n" + secret))`。
fn ding_talk(state: &MockState, request: &Captured) -> Json {
    let query = query_map(&request.query);
    let token = query.get("access_token").cloned().unwrap_or_default();
    let secret = state.ding_secrets.lock().unwrap().get(&token).cloned();
    let timestamp = query.get("timestamp").cloned().unwrap_or_default();
    let expected = secret.map(|secret| {
        STANDARD.encode(hmac256(
            secret.as_bytes(),
            &format!("{timestamp}\n{secret}"),
        ))
    });
    if expected.is_none() || query.get("sign") != expected.as_ref() {
        return json!({"errcode": 310000, "errmsg": "sign not match"});
    }
    json!({"errcode": 0, "errmsg": "ok"})
}

async fn start_mock(state: MockState) -> SocketAddr {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let router = axum::Router::new().fallback(mock_handler).with_state(state);
    tokio::spawn(async move {
        axum::serve(listener, router).await.unwrap();
    });
    addr
}

// ========== 管理端调用 ==========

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

async fn login(app: &TestApp, tenant_id: i64, username: &str, password: &str) -> Json {
    let tenant = tenant_id.to_string();
    app.post_json(
        "/admin-api/system/auth/login",
        &[("tenant-id", tenant.as_str())],
        &json!({"username": username, "password": password}),
    )
    .await
}

async fn session(app: &TestApp, tenant_id: i64, username: &str, password: &str) -> Session {
    let body = login(app, tenant_id, username, password).await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    Session {
        tenant: tenant_id.to_string(),
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    }
}

/// 找回密码事务用例的临时触发器（只建在本轮专用库，用例结束即删）。
const RESET_FAIL_TRIGGER: &str = "rust_it_sms_reset_fail";

async fn drop_reset_fail_trigger(app: &TestApp) {
    common::drop_fail_trigger(&app.db, RESET_FAIL_TRIGGER, "system_users").await;
}

const RECEIPT_FAIL_TRIGGER: &str = "rust_it_sms_receipt_fail";

async fn drop_receipt_fail_trigger(app: &TestApp) {
    common::drop_fail_trigger(&app.db, RECEIPT_FAIL_TRIGGER, "system_sms_log").await;
}

/// 用例写过的回执暂存键（固定流水号）。
const PENDING_KEYS: [&str; 4] = [
    "sms_receive_pending:ALIYUN:ali-biz-early",
    "sms_receive_pending:ALIYUN:ali-biz-early2",
    "sms_receive_pending:TENCENT:tc-serial-early",
    "sms_receive_pending:TENCENT:tc-serial-early2",
];

/// 在独立连接的事务里锁住一条短信日志（`FOR UPDATE`），返回连接池、事务与该连接的编号（MySQL
/// `CONNECTION_ID()`、PostgreSQL `pg_backend_pid()`）。提交事务即放行。
async fn lock_sms_log(log_id: i64) -> (DatabaseConnection, DatabaseTransaction, i64) {
    let db = common::connect().await;
    let backend = db.get_database_backend();
    let txn = db.begin().await.unwrap();
    let id_sql = if common::is_postgres(&db) {
        "SELECT CAST(pg_backend_pid() AS BIGINT) AS id"
    } else {
        "SELECT CAST(CONNECTION_ID() AS SIGNED) AS id"
    };
    let holder: i64 = txn
        .query_one_raw(Statement::from_string(backend, id_sql))
        .await
        .unwrap()
        .unwrap()
        .try_get("", "id")
        .unwrap();
    let (lock_sql, _) = common::dialect(
        backend,
        "SELECT id FROM system_sms_log WHERE id = ? FOR UPDATE",
    );
    let locked = txn
        .query_one_raw(Statement::from_sql_and_values(
            backend,
            lock_sql,
            vec![log_id.into()],
        ))
        .await
        .unwrap();
    assert!(locked.is_some(), "短信日志 {log_id} 不存在");
    (db, txn, holder)
}

/// 等到写接收结果的 UPDATE 正在等 `holder` 持有的行锁（MySQL `performance_schema.data_lock_waits`，PostgreSQL
/// `pg_blocking_pids`），最多 10 秒。回调在这条 UPDATE 之前读取暂存快照，此时快照已经读过。
async fn wait_receipt_update_blocked(db: &DatabaseConnection, holder: i64) {
    let sql = if common::is_postgres(db) {
        "SELECT COUNT(*) AS n FROM pg_stat_activity \
         WHERE CAST(? AS INTEGER) = ANY(pg_blocking_pids(pid)) AND query LIKE '%receive_status%'"
    } else {
        // 直接读 performance_schema：`information_schema.innodb_trx`（及基于它的 sys 视图）不一定列出
        // 自动提交语句的等待事务
        "SELECT COUNT(*) AS n FROM performance_schema.data_lock_waits w \
         JOIN performance_schema.threads b ON b.THREAD_ID = w.BLOCKING_THREAD_ID \
         JOIN performance_schema.threads r ON r.THREAD_ID = w.REQUESTING_THREAD_ID \
         WHERE b.PROCESSLIST_ID = ? AND r.PROCESSLIST_INFO LIKE '%system_sms_log%receive_status%'"
    };
    for _ in 0..200 {
        let rows = query(db, sql, vec![holder.into()]).await;
        if common::get_int(&rows[0], "n").unwrap_or_default() > 0 {
            return;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let sessions = if common::is_postgres(db) {
        "SELECT CAST(pid AS BIGINT) AS id, COALESCE(wait_event_type, '') AS state, query AS info \
         FROM pg_stat_activity WHERE query LIKE '%system_sms_log%'"
    } else {
        "SELECT CAST(ID AS SIGNED) AS id, COALESCE(STATE, '') AS state, COALESCE(INFO, '') AS info \
         FROM information_schema.PROCESSLIST WHERE COMMAND <> 'Sleep'"
    };
    let sessions: Vec<(i64, String, String)> = query(db, sessions, vec![])
        .await
        .iter()
        .map(|row| {
            (
                row.try_get("", "id").unwrap(),
                row.try_get("", "state").unwrap(),
                row.try_get("", "info").unwrap(),
            )
        })
        .collect();
    panic!("10 秒内没有看到写接收结果的 UPDATE 等待测试持有的行锁（{holder}）：{sessions:?}");
}

/// 用 Redis MONITOR 收集涉及 `key` 的命令（测试专用 Redis）。
async fn monitor_key(key: String) -> (Arc<Mutex<Vec<String>>>, tokio::task::JoinHandle<()>) {
    let url = std::env::var(common::REDIS_URL_ENV).unwrap();
    let monitor = redis::Client::open(url)
        .unwrap()
        .get_async_monitor()
        .await
        .unwrap();
    let lines = Arc::new(Mutex::new(Vec::new()));
    let sink = lines.clone();
    let task = tokio::spawn(async move {
        let mut stream = monitor.into_on_message::<String>();
        while let Some(line) = stream.next().await {
            if line.contains(&key) {
                sink.lock().unwrap().push(line);
            }
        }
    });
    (lines, task)
}

/// 等 MONITOR 收到比较删除脚本（`EVALSHA`/`EVAL`）及其内部的 `GET`，最多 5 秒，返回收集到的命令。
async fn wait_compare_delete(lines: &Mutex<Vec<String>>) -> Vec<String> {
    for _ in 0..100 {
        let seen = lines.lock().unwrap().clone();
        let script = seen
            .iter()
            .any(|line| line.contains("] \"EVAL") && !line.contains(" lua] "));
        if script && seen.iter().any(|line| line.contains(" lua] \"GET\"")) {
            return seen;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!(
        "5 秒内 MONITOR 没有收到比较删除：{:?}",
        lines.lock().unwrap()
    );
}

async fn cleanup(app: &TestApp) {
    drop_reset_fail_trigger(app).await;
    drop_receipt_fail_trigger(app).await;
    let mut redis = app.redis.clone();
    redis::cmd("DEL")
        .arg(&PENDING_KEYS)
        .query_async::<i64>(&mut redis)
        .await
        .unwrap();
    let mut mobiles = vec![
        ADMIN_MOBILE,
        DISABLED_MOBILE,
        SEND_MOBILE,
        QINIU_BROKEN_MOBILE,
        DELAY_MOBILE,
        DELAY_MOBILE2,
        TRANSPORT_MOBILE,
    ];
    mobiles.extend(LIMIT_MOBILES);
    for mobile in mobiles {
        execute(
            &app.db,
            "DELETE FROM system_sms_code WHERE mobile = ?",
            vec![mobile.into()],
        )
        .await;
        execute(
            &app.db,
            "DELETE FROM system_sms_log WHERE mobile = ?",
            vec![mobile.into()],
        )
        .await;
    }
    execute(
        &app.db,
        "DELETE FROM system_sms_log WHERE template_code LIKE ?",
        vec![format!("{CODE_PREFIX}%").into()],
    )
    .await;
    execute(
        &app.db,
        "DELETE FROM system_sms_template WHERE code LIKE ?",
        vec![format!("{CODE_PREFIX}%").into()],
    )
    .await;
    execute(
        &app.db,
        "DELETE FROM system_sms_channel WHERE remark = ?",
        vec![REMARK.into()],
    )
    .await;
}

async fn create_channel(app: &TestApp, admin: &Session, body: Json) -> i64 {
    let created = app
        .post_json(
            "/admin-api/system/sms-channel/create",
            &admin.headers(),
            &body,
        )
        .await;
    assert_eq!(created["code"], 0, "{created}");
    created["data"].as_i64().unwrap()
}

fn channel_body(signature: &str, code: &str, api_key: &str, api_secret: &str, status: i32) -> Json {
    json!({
        "signature": signature,
        "code": code,
        "status": status,
        "remark": REMARK,
        "apiKey": api_key,
        "apiSecret": api_secret,
        "callbackUrl": "https://example.com/sms/callback",
    })
}

fn template_body(code: &str, channel_id: i64, api_template_id: &str, status: i32) -> Json {
    json!({
        "type": 2,
        "status": status,
        "code": code,
        "name": format!("{code} 名称"),
        "content": "您好 {name}，验证码 {code}，再说一次 {code}",
        "remark": "rust-it",
        "apiTemplateId": api_template_id,
        "channelId": channel_id,
    })
}

async fn create_template(app: &TestApp, admin: &Session, body: &Json) -> Json {
    app.post_json(
        "/admin-api/system/sms-template/create",
        &admin.headers(),
        body,
    )
    .await
}

async fn send_sms(app: &TestApp, admin: &Session, body: Json) -> Json {
    app.post_json(
        "/admin-api/system/sms-template/send-sms",
        &admin.headers(),
        &body,
    )
    .await
}

async fn get_log(app: &TestApp, admin: &Session, log_id: i64) -> Json {
    let body = app
        .get(
            &format!("/admin-api/system/sms-log/get?id={log_id}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    body["data"].clone()
}

/// 发送是后台任务：轮询日志直到发送状态离开 INIT（0），最多 20 秒。
async fn wait_log(app: &TestApp, admin: &Session, log_id: i64) -> Json {
    for _ in 0..200 {
        let log = get_log(app, admin, log_id).await;
        if log["sendStatus"] != 0 {
            return log;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    panic!("短信日志 {log_id} 20 秒内仍是 INIT");
}

async fn send_and_wait(app: &TestApp, admin: &Session, code: &str, mobile: &str) -> Json {
    let sent = send_sms(
        app,
        admin,
        json!({"mobile": mobile, "templateCode": code, "templateParams": {"name": "芋 道", "code": 9527, "extra": "x"}}),
    )
    .await;
    assert_eq!(sent["code"], 0, "{sent}");
    wait_log(app, admin, sent["data"].as_i64().unwrap()).await
}

async fn post_raw(app: &TestApp, uri: &str, content_type: &str, body: &str) -> Json {
    let request = axum::http::Request::builder()
        .method(Method::POST)
        .uri(uri)
        .header(header::CONTENT_TYPE, content_type)
        .body(axum::body::Body::from(body.to_string()))
        .unwrap();
    app.call(request).await
}

async fn export(app: &TestApp, admin: &Session, uri: &str, filename: &str) -> Vec<Vec<Data>> {
    let request = common::build(Method::GET, uri, &admin.headers(), None);
    let (status, headers, bytes) = app.raw(request).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(
        headers[header::CONTENT_DISPOSITION].to_str().unwrap(),
        format!("attachment;filename={}", common::encode(filename))
    );
    let mut workbook = calamine::open_workbook_auto_from_rs(Cursor::new(bytes)).unwrap();
    let names = workbook.sheet_names();
    assert_eq!(names, vec!["数据".to_string()]);
    let range = workbook.worksheet_range("数据").unwrap();
    range.rows().map(<[Data]>::to_vec).collect()
}

fn text(value: &str) -> Data {
    Data::String(value.to_string())
}

async fn last_code(app: &TestApp, mobile: &str) -> (i64, String) {
    let rows = query(
        &app.db,
        "SELECT id, code FROM system_sms_code WHERE mobile = ? AND deleted = 0 ORDER BY id DESC LIMIT 1",
        vec![mobile.into()],
    )
    .await;
    let row = rows.first().expect("应已生成验证码");
    (
        row.try_get("", "id").unwrap(),
        row.try_get("", "code").unwrap(),
    )
}

/// 把该手机号的验证码记录整体往前挪，用来越过发送间隔。
async fn age_codes(app: &TestApp, mobile: &str, minutes: i64) {
    let sql = if common::is_postgres(&app.db) {
        "UPDATE system_sms_code SET create_time = create_time - make_interval(mins => CAST(? AS INTEGER)) WHERE mobile = ?"
    } else {
        "UPDATE system_sms_code SET create_time = DATE_SUB(create_time, INTERVAL ? MINUTE) WHERE mobile = ?"
    };
    execute(&app.db, sql, vec![minutes.into(), mobile.into()]).await;
}

/// 把该手机号的验证码创建时间都设为服务时钟的 `minutes` 分钟前：越过发送间隔，且日期由调用方先用
/// [`stay_in_period`] 确定（不随数据库会话时区或此前等待的时长变化）。
async fn backdate_codes(app: &TestApp, mobile: &str, minutes: i64) {
    let at = yudao_framework::common::util::time::now() - TimeDelta::minutes(minutes);
    execute(
        &app.db,
        "UPDATE system_sms_code SET create_time = ? WHERE mobile = ?",
        vec![at.into(), mobile.into()],
    )
    .await;
}

const DAY: TimeDelta = TimeDelta::days(1);
const HOUR: TimeDelta = TimeDelta::hours(1);

/// 按服务时区等到 `[现在 - back, 现在 + ahead]` 落在同一个整 `period`（天或小时）内再继续。每日条数按最新一条的
/// 创建日期、IP 额度按日期或小时分键，用例把记录往前挪或连续发送时跨零点（整点）会换「今天」（当前小时）。
async fn stay_in_period(period: TimeDelta, back: TimeDelta, ahead: TimeDelta) {
    use chrono::Timelike;
    let now = yudao_framework::common::util::time::now();
    let secs = i64::from(now.time().num_seconds_from_midnight());
    let start = now.date().and_time(chrono::NaiveTime::MIN)
        + TimeDelta::seconds(secs - secs % period.num_seconds());
    let end = start + period;
    let resume = if now + ahead >= end {
        end + back
    } else if now - back < start {
        start + back
    } else {
        return;
    };
    tokio::time::sleep((resume - now).to_std().unwrap() + Duration::from_millis(50)).await;
}

/// 该 IP 各日期的当日发送计数之和：用例的几次发送可能落在零点两侧。
async fn ip_day_total(app: &TestApp, ip: &str) -> i64 {
    let mut redis = app.redis.clone();
    let keys: Vec<String> = redis::cmd("KEYS")
        .arg(format!("sms_code_send_ip_count:*:{ip}"))
        .query_async(&mut redis)
        .await
        .unwrap();
    let mut total = 0;
    for key in keys {
        total += redis_count(app, &key).await.unwrap_or(0);
    }
    total
}

fn random_ip() -> String {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .subsec_nanos();
    format!(
        "10.{}.{}.{}",
        nanos % 250 + 1,
        (nanos / 250) % 250 + 1,
        (nanos / 62_500) % 250 + 1
    )
}

async fn auth_post(app: &TestApp, tenant: &str, ip: &str, uri: &str, body: Json) -> Json {
    app.post_json(
        uri,
        &[("tenant-id", tenant), ("X-Forwarded-For", ip)],
        &body,
    )
    .await
}

/// 访问日志异步写入：轮询到条数不少于 `count` 为止，返回 `(operate_type, request_params)`。
async fn access_logs(
    app: &TestApp,
    url: &str,
    column: &str,
    value: sea_orm::Value,
    count: usize,
) -> Vec<(i32, String)> {
    let sql = format!(
        "SELECT operate_type, request_params FROM infra_api_access_log WHERE request_url = ? AND {column} = ? ORDER BY id"
    );
    for _ in 0..100 {
        let rows = query(&app.db, &sql, vec![url.into(), value.clone()]).await;
        if rows.len() >= count {
            return rows
                .iter()
                .map(|row| {
                    (
                        i32::try_from(common::get_int(row, "operate_type").unwrap()).unwrap(),
                        row.try_get("", "request_params").unwrap(),
                    )
                })
                .collect();
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("{url} 的访问日志 5 秒内不足 {count} 条");
}

async fn redis_count(app: &TestApp, key: &str) -> Option<i64> {
    let mut redis = app.redis.clone();
    redis::cmd("GET")
        .arg(key)
        .query_async::<Option<i64>>(&mut redis)
        .await
        .unwrap()
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL 与 YUDAO_TEST_REDIS_URL"]
async fn sms_channel_template_log_send_callback_and_code() {
    let state = MockState::default();
    let mock = start_mock(state.clone()).await;
    let mut app = TestApp::new().await;
    app.config.sms_api_base_override = Some(format!("http://{mock}"));
    app.config.sms_code.send_maximum_quantity_per_ip_per_hour = 4;
    cleanup(&app).await;
    let fixture = Fixture::new("sms");
    fixture.cleanup(&app.db).await;
    let tenant_id = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant = tenant_id.to_string();
    let admin_id = fixture
        .user(&app.db, tenant_id, "rustsmsadm", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant_id, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant_id, admin_id, role).await;
    let plain_id = fixture
        .user(&app.db, tenant_id, "rustsmsplain", "pass1234", 0)
        .await;
    let disabled_id = fixture
        .user(&app.db, tenant_id, "rustsmsoff", "pass1234", 1)
        .await;
    for (id, mobile) in [
        (admin_id, ADMIN_MOBILE),
        (plain_id, SEND_MOBILE),
        (disabled_id, DISABLED_MOBILE),
    ] {
        execute(
            &app.db,
            "UPDATE system_users SET mobile = ? WHERE id = ?",
            vec![mobile.into(), id.into()],
        )
        .await;
    }
    for (index, mobile) in LIMIT_MOBILES.iter().enumerate() {
        let id = fixture
            .user(
                &app.db,
                tenant_id,
                &format!("rustsmslim{index}"),
                "pass1234",
                0,
            )
            .await;
        execute(
            &app.db,
            "UPDATE system_users SET mobile = ? WHERE id = ?",
            vec![(*mobile).into(), id.into()],
        )
        .await;
    }
    // 种子渠道 4（钉钉调试）承载验证码模板：把它的加签密钥告诉本地服务
    let seed = query(
        &app.db,
        "SELECT api_key, api_secret FROM system_sms_channel WHERE id = 4 AND deleted = 0",
        vec![],
    )
    .await;
    let seed_token: String = seed[0].try_get("", "api_key").unwrap();
    let seed_secret: String = seed[0].try_get("", "api_secret").unwrap();
    state.ding_secrets.lock().unwrap().extend([
        (DING_TOKEN.to_string(), DING_SECRET.to_string()),
        (seed_token, seed_secret),
    ]);
    let admin = session(&app, tenant_id, "rustsmsadm", "pass1234").await;
    let plain = session(&app, tenant_id, "rustsmsplain", "pass1234").await;

    // ===== 渠道：校验、无权限、创建、读取、分页、精简列表 =====
    let mut bad = channel_body("芋道", "ALIYUN", ALIYUN_KEY, ALIYUN_SECRET, 0);
    bad["signature"] = Json::Null;
    let body = app
        .post_json(
            "/admin-api/system/sms-channel/create",
            &admin.headers(),
            &bad,
        )
        .await;
    assert_eq!(body["msg"], "请求参数不正确:短信签名不能为空", "{body}");
    bad["signature"] = json!("芋道");
    bad["callbackUrl"] = json!("not a url");
    let body = app
        .post_json(
            "/admin-api/system/sms-channel/create",
            &admin.headers(),
            &bad,
        )
        .await;
    assert_eq!(body["msg"], "请求参数不正确:回调 URL 格式不正确", "{body}");
    let body = app
        .post_json(
            "/admin-api/system/sms-channel/create",
            &plain.headers(),
            &channel_body("芋道", "ALIYUN", ALIYUN_KEY, ALIYUN_SECRET, 0),
        )
        .await;
    assert_eq!(body["code"], 403, "{body}");

    let aliyun = create_channel(
        &app,
        &admin,
        channel_body("阿里测试", "ALIYUN", ALIYUN_KEY, ALIYUN_SECRET, 0),
    )
    .await;
    let tencent = create_channel(
        &app,
        &admin,
        channel_body(
            "腾讯测试",
            "TENCENT",
            &format!("{TENCENT_ID} 1400000001"),
            TENCENT_SECRET,
            0,
        ),
    )
    .await;
    let mut huawei_body = channel_body(
        "华为测试",
        "HUAWEI",
        &format!("{HUAWEI_KEY} 8824000001"),
        HUAWEI_SECRET,
        0,
    );
    huawei_body["callbackUrl"] = json!("https://example.com/sms/huawei");
    let huawei = create_channel(&app, &admin, huawei_body).await;
    let qiniu = create_channel(
        &app,
        &admin,
        channel_body("七牛测试", "QINIU", QINIU_KEY, QINIU_SECRET, 0),
    )
    .await;
    let ding = create_channel(
        &app,
        &admin,
        channel_body("钉钉测试", "DEBUG_DING_TALK", DING_TOKEN, DING_SECRET, 0),
    )
    .await;
    let wrong_secret = create_channel(
        &app,
        &admin,
        channel_body("阿里错密", "ALIYUN", ALIYUN_KEY, "wrong-secret", 0),
    )
    .await;
    let disabled_channel = create_channel(
        &app,
        &admin,
        channel_body("关闭渠道", "DEBUG_DING_TALK", DING_TOKEN, DING_SECRET, 1),
    )
    .await;
    let got = app
        .get(
            &format!("/admin-api/system/sms-channel/get?id={tencent}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(got["data"]["apiKey"], format!("{TENCENT_ID} 1400000001"));
    assert_eq!(got["data"]["apiSecret"], TENCENT_SECRET);
    assert_eq!(got["data"]["status"], 0);
    let page = app
        .get(
            "/admin-api/system/sms-channel/page?pageNo=1&pageSize=10&signature=%E5%85%B3%E9%97%AD&status=1",
            &admin.headers(),
        )
        .await;
    assert_eq!(page["data"]["total"], 1, "{page}");
    assert_eq!(page["data"]["list"][0]["id"], disabled_channel);
    let simple = app
        .get(
            "/admin-api/system/sms-channel/simple-list",
            &plain.headers(),
        )
        .await;
    let ids: Vec<i64> = simple["data"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["id"].as_i64().unwrap())
        .collect();
    assert!(ids.contains(&disabled_channel), "精简列表包含关闭的渠道");
    assert!(ids.windows(2).all(|w| w[0] < w[1]), "按编号升序：{ids:?}");
    // 更新：remark 为 null 时不改
    let mut update = channel_body("阿里测试", "ALIYUN", ALIYUN_KEY, ALIYUN_SECRET, 0);
    update["id"] = json!(aliyun);
    update["remark"] = Json::Null;
    let body = app
        .send(
            Method::PUT,
            "/admin-api/system/sms-channel/update",
            &admin.headers(),
            Some(&update),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let got = app
        .get(
            &format!("/admin-api/system/sms-channel/get?id={aliyun}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(got["data"]["remark"], REMARK);

    // ===== 模板：渠道校验、API 模板审核、编码重复、参数解析 =====
    let code = |suffix: &str| format!("{CODE_PREFIX}{suffix}");
    let body = create_template(
        &app,
        &admin,
        &template_body(&code("x"), 999_999_999, "SMS_OK", 0),
    )
    .await;
    assert_eq!(body["code"], 1_002_011_000, "{body}");
    let body = create_template(
        &app,
        &admin,
        &template_body(&code("x"), disabled_channel, "x", 0),
    )
    .await;
    assert_eq!(body["code"], 1_002_011_001, "{body}");
    let body = create_template(
        &app,
        &admin,
        &template_body(&code("x"), aliyun, "SMS_CHECKING", 0),
    )
    .await;
    assert_eq!(body["code"], 1_002_012_003, "{body}");
    let body = create_template(
        &app,
        &admin,
        &template_body(&code("x"), aliyun, "SMS_FAIL", 0),
    )
    .await;
    assert_eq!(body["code"], 1_002_012_004, "{body}");
    assert_eq!(
        body["msg"],
        "短信 API 模版无法使用，原因：审批不通过，签名不合规"
    );
    let body = create_template(
        &app,
        &admin,
        &template_body(&code("x"), aliyun, "SMS_MISSING", 0),
    )
    .await;
    assert_eq!(body["code"], 1_002_012_005, "{body}");
    let body = create_template(
        &app,
        &admin,
        &template_body(&code("x"), wrong_secret, "SMS_OK", 0),
    )
    .await;
    assert_eq!(
        body["code"], 1_002_012_005,
        "签名不对时阿里云返回错误码，按查不到处理：{body}"
    );
    let body = create_template(&app, &admin, &template_body(&code("x"), tencent, "abc", 0)).await;
    assert_eq!(body["code"], 1_002_012_002, "{body}");
    assert_eq!(
        body["msg"],
        "短信 API 模板调用失败，原因是：NumberFormatException: For input string: \"abc\""
    );
    let body = create_template(&app, &admin, &template_body(&code("x"), huawei, "tpl", 0)).await;
    assert_eq!(
        body["msg"],
        "短信 API 模板调用失败，原因是：IllegalArgumentException: 格式不正确，需要满足：apiTemplateId sender"
    );

    let mut template_ids = HashMap::new();
    for (suffix, channel, api_template_id, status) in [
        ("aliyun", aliyun, "SMS_OK", 0),
        ("tencent", tencent, "1234567", 0),
        ("huawei", huawei, "tpl-hw 8824000001", 0),
        ("qiniu", qiniu, "tpl-qn", 0),
        ("ding", ding, "4383920", 0),
        ("off", ding, "4383920", 1),
    ] {
        let body = create_template(
            &app,
            &admin,
            &template_body(&code(suffix), channel, api_template_id, status),
        )
        .await;
        assert_eq!(body["code"], 0, "{suffix}: {body}");
        template_ids.insert(suffix, body["data"].as_i64().unwrap());
    }
    // 渠道签名对不上的模板：模板查询直接写库（创建时会被 API 校验拦下）
    execute(
        &app.db,
        "INSERT INTO system_sms_template (type, status, code, name, content, params, api_template_id, channel_id, channel_code) \
         VALUES (2, 0, ?, 'wrong', '您好 {name}', '[\"name\"]', 'SMS_OK', ?, 'ALIYUN')",
        vec![code("wrong").into(), wrong_secret.into()],
    )
    .await;
    let body = create_template(
        &app,
        &admin,
        &template_body(&code("aliyun"), aliyun, "SMS_OK", 0),
    )
    .await;
    assert_eq!(body["code"], 1_002_012_001, "{body}");
    assert_eq!(
        body["msg"],
        format!("已经存在编码为【{}】的短信模板", code("aliyun"))
    );
    let got = app
        .get(
            &format!(
                "/admin-api/system/sms-template/get?id={}",
                template_ids["tencent"]
            ),
            &admin.headers(),
        )
        .await;
    assert_eq!(got["data"]["params"], json!(["name", "code", "code"]));
    assert_eq!(got["data"]["channelCode"], "TENCENT");
    let simple = app
        .get(
            "/admin-api/system/sms-template/simple-list",
            &plain.headers(),
        )
        .await;
    let simple_ids: Vec<i64> = simple["data"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["id"].as_i64().unwrap())
        .collect();
    assert!(simple_ids.contains(&template_ids["ding"]));
    assert!(
        !simple_ids.contains(&template_ids["off"]),
        "精简列表只含开启的模板"
    );
    // 有模板引用的渠道不能删
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/sms-channel/delete?id={ding}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 1_002_011_002, "{body}");

    // ===== 发送：校验、五个渠道、签名不对、渠道异常、模板关闭 =====
    let body = send_sms(&app, &admin, json!({"templateCode": code("ding")})).await;
    assert_eq!(body["msg"], "请求参数不正确:手机号不能为空", "{body}");
    let body = send_sms(
        &app,
        &admin,
        json!({"mobile": SEND_MOBILE, "templateCode": code("nope"), "templateParams": {}}),
    )
    .await;
    assert_eq!(body["code"], 1_002_013_002, "{body}");
    let body = send_sms(
        &app,
        &admin,
        json!({"mobile": SEND_MOBILE, "templateCode": code("ding"), "templateParams": {"code": 1}}),
    )
    .await;
    assert_eq!(body["code"], 1_002_013_001, "{body}");
    assert_eq!(body["msg"], "模板参数(name)缺失");
    let body = send_sms(
        &app,
        &plain,
        json!({"mobile": SEND_MOBILE, "templateCode": code("ding"), "templateParams": {}}),
    )
    .await;
    assert_eq!(body["code"], 403, "{body}");

    let mut serials = HashMap::new();
    for suffix in ["aliyun", "tencent", "huawei", "qiniu", "ding"] {
        let log = send_and_wait(&app, &admin, &code(suffix), SEND_MOBILE).await;
        assert_eq!(log["sendStatus"], 10, "{suffix}: {log}");
        assert_eq!(
            log["templateContent"],
            "您好 芋 道，验证码 9527，再说一次 9527"
        );
        assert_eq!(
            log["templateParams"],
            json!({"code": 9527, "extra": "x", "name": "芋 道"})
        );
        assert_eq!(log["userType"], 2);
        assert!(log["userId"].is_null());
        assert_eq!(log["receiveStatus"], 0);
        assert!(log["sendTime"].is_i64());
        serials.insert(
            suffix,
            (log["id"].as_i64().unwrap(), log["apiSerialNo"].clone()),
        );
        match suffix {
            "aliyun" => {
                assert_eq!(log["apiSendCode"], "OK");
                assert!(
                    log["apiRequestId"]
                        .as_str()
                        .unwrap()
                        .starts_with("ali-req-")
                );
                assert!(log["apiSerialNo"].as_str().unwrap().starts_with("ali-biz-"));
            }
            "tencent" => {
                assert!(log["apiSendCode"].is_null());
                assert_eq!(log["apiSendMsg"], "send success");
            }
            "huawei" => assert_eq!(log["apiSendCode"], "000000"),
            "qiniu" => assert!(log["apiSerialNo"].as_str().unwrap().starts_with("qn-msg-")),
            _ => {
                assert_eq!(log["apiSendCode"], "0");
                assert_eq!(log["apiSendMsg"], "ok");
            }
        }
    }
    // 本地服务收到的请求：Host 头保留真实域名，参数按模板参数顺序
    let captured = state.captured();
    let find = |host: &str, path: &str| {
        captured
            .iter()
            .rev()
            .find(|c| c.host == host && c.path == path && c.method == "POST")
            .unwrap_or_else(|| panic!("没有收到 {host}{path}"))
            .clone()
    };
    let ali = find("dysmsapi.aliyuncs.com", "/");
    let ali_query = query_map(&ali.query);
    // 模板里 {code} 出现两次：Java 经 LinkedHashMap 去重
    assert_eq!(
        ali_query["TemplateParam"],
        r#"{"name":"芋 道","code":9527}"#
    );
    assert_eq!(ali_query["SignName"], "阿里测试");
    assert_eq!(ali_query["OutId"], serials["aliyun"].0.to_string());
    let tc: Json = serde_json::from_str(&find("sms.tencentcloudapi.com", "/").body).unwrap();
    assert_eq!(tc["TemplateParamSet"], json!(["芋 道", "9527", "9527"]));
    assert_eq!(tc["SmsSdkAppId"], "1400000001");
    let hw = query_map(
        &find(
            "smsapi.cn-north-4.myhuaweicloud.com:443",
            "/sms/batchSendSms/v1",
        )
        .body,
    );
    assert_eq!(hw["templateParas"], r#"["芋 道","9527","9527"]"#);
    assert_eq!(hw["templateId"], "tpl-hw 8824000001");
    assert_eq!(hw["statusCallback"], "https://example.com/sms/huawei");
    assert_eq!(hw["extend"], serials["huawei"].0.to_string());
    let qn: Json =
        serde_json::from_str(&find("sms.qiniuapi.com", "/v1/message/single").body).unwrap();
    assert_eq!(qn["parameters"], json!({"name": "芋 道", "code": 9527}));
    assert_eq!(qn["seq"], serials["qiniu"].0.to_string());
    let dt = captured
        .iter()
        .rev()
        .find(|c| c.path == "/robot/send" && query_map(&c.query)["access_token"] == DING_TOKEN)
        .unwrap();
    let dt: Json = serde_json::from_str(&dt.body).unwrap();
    assert_eq!(
        dt["text"]["content"],
        format!(
            "【模拟短信】\n手机号：{SEND_MOBILE}\n短信日志编号：{}\n模板参数：{{name=芋 道, code=9527}}",
            serials["ding"].0
        )
    );

    let log = send_and_wait(&app, &admin, &code("wrong"), SEND_MOBILE).await;
    assert_eq!(log["sendStatus"], 20, "{log}");
    assert_eq!(log["apiSendCode"], "SignatureDoesNotMatch");
    assert_eq!(log["apiRequestId"], "ali-req-bad");
    // 厂商业务失败：只存按错误码生成的固定文案，不存厂商的 Message 原文
    assert_eq!(
        log["apiSendMsg"], "渠道返回失败，错误码 SignatureDoesNotMatch",
        "{log}"
    );
    // 传输失败：固定文案，不带地址与底层错误链
    let log = send_and_wait(&app, &admin, &code("aliyun"), TRANSPORT_MOBILE).await;
    assert_eq!(log["sendStatus"], 20, "{log}");
    assert_eq!(log["apiSendCode"], "EXCEPTION");
    assert_eq!(log["apiSendMsg"], "请求短信渠道失败", "{log}");
    let log = send_and_wait(&app, &admin, &code("qiniu"), QINIU_BROKEN_MOBILE).await;
    assert_eq!(log["sendStatus"], 20, "{log}");
    assert_eq!(log["apiSendCode"], "EXCEPTION");
    assert_eq!(log["apiSendMsg"], "响应不是合法的 JSON", "{log}");
    let before = state.captured().len();
    let sent = send_sms(
        &app,
        &admin,
        json!({"mobile": SEND_MOBILE, "templateCode": code("off"), "templateParams": {"name": "a", "code": 1}}),
    )
    .await;
    let log = get_log(&app, &admin, sent["data"].as_i64().unwrap()).await;
    assert_eq!(log["sendStatus"], 30, "模板关闭：只记录不发送");
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(state.captured().len(), before, "模板关闭时不请求渠道");

    // ===== 回调：免登录、免租户；渠道与流水号都对上才更新 =====
    let (ali_log, ali_serial) = serials["aliyun"].clone();
    let callback = json!([{
        "phone_number": SEND_MOBILE, "report_time": "2026-12-05 10:11:12", "success": false,
        "err_code": "DELIVERY_FAIL", "err_msg": "失败", "biz_id": "not-ours", "out_id": ali_log.to_string(),
    }]);
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &callback.to_string(),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(
        get_log(&app, &admin, ali_log).await["receiveStatus"],
        0,
        "流水号不符时不更新"
    );
    let callback = json!([{
        "phone_number": SEND_MOBILE, "report_time": "2026-12-05 10:11:12", "success": true,
        "err_code": "DELIVERED", "err_msg": "用户接收成功", "biz_id": ali_serial, "out_id": ali_log.to_string(),
    }]);
    post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &callback.to_string(),
    )
    .await;
    let log = get_log(&app, &admin, ali_log).await;
    assert_eq!(log["receiveStatus"], 10, "{log}");
    assert_eq!(log["apiReceiveCode"], "DELIVERED");
    assert_eq!(log["apiReceiveMsg"], "用户接收成功");
    assert!(log["receiveTime"].is_i64());
    // 阿里云的流水号拿到腾讯云回调里：渠道不符，不更新
    let tencent_callback = |sid: &Json| {
        json!([{"user_receive_time": "2026-12-05 10:11:12", "mobile": SEND_MOBILE, "report_status": "FAIL",
                "errmsg": "MK:0001", "description": "空号", "sid": sid}])
        .to_string()
    };
    post_raw(
        &app,
        "/admin-api/system/sms/callback/tencent",
        "application/json",
        &tencent_callback(&ali_serial),
    )
    .await;
    assert_eq!(get_log(&app, &admin, ali_log).await["receiveStatus"], 10);
    let (tc_log, tc_serial) = serials["tencent"].clone();
    post_raw(
        &app,
        "/admin-api/system/sms/callback/tencent",
        "application/json",
        &tencent_callback(&tc_serial),
    )
    .await;
    let log = get_log(&app, &admin, tc_log).await;
    assert_eq!(log["receiveStatus"], 20, "{log}");
    assert_eq!(log["apiReceiveMsg"], "空号");
    let (hw_log, hw_serial) = serials["huawei"].clone();
    let form = format!(
        "smsMsgId={}&status=DELIVRD&statusDesc=%E6%88%90%E5%8A%9F&to=%2B86{SEND_MOBILE}&updateTime=2026-12-05T02%3A11%3A12Z&extend={hw_log}",
        hw_serial.as_str().unwrap()
    );
    post_raw(
        &app,
        "/admin-api/system/sms/callback/huawei",
        "application/x-www-form-urlencoded",
        &form,
    )
    .await;
    let log = get_log(&app, &admin, hw_log).await;
    assert_eq!(log["receiveStatus"], 10, "{log}");
    assert_eq!(log["apiReceiveCode"], "DELIVRD");
    let (qn_log, qn_serial) = serials["qiniu"].clone();
    let qiniu_callback = json!({"items": [{"mobile": SEND_MOBILE, "message_id": qn_serial, "status": "UNDELIV",
        "delivrd_at": 1_764_900_000, "seq": qn_log.to_string()}]});
    post_raw(
        &app,
        "/admin-api/system/sms/callback/qiniu",
        "application/json",
        &qiniu_callback.to_string(),
    )
    .await;
    let log = get_log(&app, &admin, qn_log).await;
    assert_eq!(log["receiveStatus"], 20, "{log}");
    assert_eq!(log["apiReceiveMsg"], "UNDELIV");
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/huawei",
        "application/x-www-form-urlencoded",
        "status=DELIVRD",
    )
    .await;
    assert_ne!(body["code"], 0, "报文不完整时报错：{body}");

    // ===== 日志分页与导出 =====
    let page = app
        .get(
            &format!(
                "/admin-api/system/sms-log/page?pageNo=1&pageSize=50&mobile={}&sendStatus=10&receiveStatus=10&channelId={aliyun}",
                &SEND_MOBILE[3..]
            ),
            &admin.headers(),
        )
        .await;
    assert_eq!(page["data"]["total"], 1, "{page}");
    assert_eq!(page["data"]["list"][0]["id"], ali_log);
    let body = app
        .get(
            "/admin-api/system/sms-log/page?pageNo=1&pageSize=10",
            &plain.headers(),
        )
        .await;
    assert_eq!(body["code"], 403);
    let rows = export(
        &app,
        &admin,
        &format!("/admin-api/system/sms-log/export-excel?channelId={aliyun}&mobile={SEND_MOBILE}"),
        "短信日志.xls",
    )
    .await;
    assert_eq!(rows[0].len(), 23);
    assert_eq!(rows[0][0], text("编号"));
    assert_eq!(rows[0][7], text("短信参数"));
    let row = rows
        .iter()
        .find(|r| r[0] == text(&ali_log.to_string()))
        .unwrap();
    assert_eq!(row[2], text("ALIYUN"));
    assert_eq!(row[5], text("通知"));
    assert_eq!(row[7], text(r#"{"code":9527,"extra":"x","name":"芋 道"}"#));
    assert_eq!(row[11], text("管理员"));
    assert_eq!(row[12], text("发送成功"));
    assert_eq!(row[18], text("接收成功"));
    let rows = export(
        &app,
        &admin,
        &format!(
            "/admin-api/system/sms-template/export-excel?code={CODE_PREFIX}&channelId={tencent}"
        ),
        "短信模板.xls",
    )
    .await;
    assert_eq!(
        rows[0],
        [
            "编号",
            "短信签名",
            "开启状态",
            "模板编码",
            "模板名称",
            "模板内容",
            "备注",
            "短信 API 的模板编号",
            "短信渠道编号",
            "短信渠道编码",
            "创建时间",
        ]
        .map(text)
    );
    assert_eq!(rows.len(), 2, "{rows:?}");
    assert_eq!(rows[1][1], text("通知"));
    assert_eq!(rows[1][2], text("开启"));
    assert_eq!(rows[1][9], text("腾讯云"));
    assert!(matches!(rows[1][10], Data::DateTime(_)));
    // 两个导出接口的访问日志操作类型为导出（5）
    for url in [
        "/admin-api/system/sms-log/export-excel",
        "/admin-api/system/sms-template/export-excel",
    ] {
        let logs = access_logs(&app, url, "tenant_id", tenant_id.into(), 1).await;
        assert!(logs.iter().all(|(kind, _)| *kind == 5), "{url}: {logs:?}");
    }

    // 空请求体：华为云、七牛云（Java `@RequestBody String`）报 400，阿里云、腾讯云按报文解析失败报系统异常
    for (channel, expected) in [
        ("huawei", 400),
        ("qiniu", 400),
        ("aliyun", 500),
        ("tencent", 500),
    ] {
        let body = post_raw(
            &app,
            &format!("/admin-api/system/sms/callback/{channel}"),
            "application/json",
            "",
        )
        .await;
        assert_eq!(body["code"], expected, "{channel}: {body}");
        if expected == 400 {
            assert_eq!(body["msg"], "请求参数类型错误: request body 缺失");
        }
    }

    // 回执早于发送结果回写：真实发送挂在本地渠道服务上（日志 INIT、没有流水号）时推回执，
    // 应答成功并暂存；放行发送、回写流水号后由发送任务应用，不依赖渠道重推
    let pending_key =
        |channel: &str, serial: &str| format!("sms_receive_pending:{channel}:{serial}");
    let redis_exists = |key: String| {
        let mut redis = app.redis.clone();
        async move {
            redis::cmd("EXISTS")
                .arg(key)
                .query_async::<i64>(&mut redis)
                .await
                .unwrap()
                == 1
        }
    };
    // 发送任务先写库、再按值删除暂存：看到接收结果后等暂存删除（最多 5 秒）
    let wait_pending_gone = |key: String| async move {
        for _ in 0..100 {
            if !redis_exists(key.clone()).await {
                return;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        panic!("暂存 {key} 5 秒内仍未删除");
    };
    let wait_receive = |log_id: i64| {
        let app = &app;
        let admin = &admin;
        async move {
            for _ in 0..100 {
                let log = get_log(app, admin, log_id).await;
                if log["receiveStatus"] != 0 {
                    return log;
                }
                tokio::time::sleep(Duration::from_millis(100)).await;
            }
            panic!("短信日志 {log_id} 10 秒内仍未更新接收结果");
        }
    };
    let delayed_send = |template: String, mobile: &'static str| {
        let app = &app;
        let admin = &admin;
        let state = &state;
        async move {
            let before = state
                .captured()
                .iter()
                .filter(|c| c.query.contains(mobile) || c.body.contains(mobile))
                .count();
            let sent = send_sms(
                app,
                admin,
                json!({"mobile": mobile, "templateCode": template, "templateParams": {"name": "芋 道", "code": 9527, "extra": "x"}}),
            )
            .await;
            let log_id = sent["data"].as_i64().unwrap();
            // 等请求到达本地渠道服务：此时发送任务正在等应答
            for _ in 0..100 {
                let arrived = state
                    .captured()
                    .iter()
                    .filter(|c| c.query.contains(mobile) || c.body.contains(mobile))
                    .count();
                if arrived > before {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
            let log = get_log(app, admin, log_id).await;
            assert_eq!(log["sendStatus"], 0, "{log}");
            assert!(log["apiSerialNo"].is_null(), "{log}");
            log_id
        }
    };

    // 阿里云：带日志编号
    let early_id = delayed_send(code("aliyun"), DELAY_MOBILE).await;
    let early_callback = json!([{
        "phone_number": DELAY_MOBILE, "report_time": "2026-12-05 10:11:12", "success": true,
        "err_code": "DELIVERED", "err_msg": "ok", "biz_id": "ali-biz-early", "out_id": early_id.to_string(),
    }])
    .to_string();
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &early_callback,
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(get_log(&app, &admin, early_id).await["receiveStatus"], 0);
    assert!(redis_exists(pending_key("ALIYUN", "ali-biz-early")).await);
    state.release.notify_one();
    let log = wait_receive(early_id).await;
    assert_eq!(log["sendStatus"], 10, "{log}");
    assert_eq!(log["apiSerialNo"], "ali-biz-early");
    assert_eq!(log["receiveStatus"], 10, "{log}");
    assert_eq!(log["apiReceiveCode"], "DELIVERED");
    wait_pending_gone(pending_key("ALIYUN", "ali-biz-early")).await;
    // 重复推送同一回执：已回写流水号，直接更新为同样的值
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &early_callback,
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(get_log(&app, &admin, early_id).await["receiveStatus"], 10);

    // 腾讯云：回执没有日志编号，该渠道有在途发送时按流水号暂存；流水号相同的日志优先
    let tencent_receipt = |sid: &str, description: &str| {
        json!([{"user_receive_time": "2026-12-05 10:11:12", "mobile": DELAY_MOBILE, "report_status": "SUCCESS",
                "errmsg": "DELIVRD", "description": description, "sid": sid}])
        .to_string()
    };
    // 没有在途发送：对不上的流水号不暂存
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/tencent",
        "application/json",
        &tencent_receipt("tc-serial-early", "用户短信送达成功"),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert!(!redis_exists(pending_key("TENCENT", "tc-serial-early")).await);
    // 两条腾讯云发送同时在途
    let first_id = delayed_send(code("tencent"), DELAY_MOBILE).await;
    let second_id = delayed_send(code("tencent"), DELAY_MOBILE2).await;
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/tencent",
        "application/json",
        &tencent_receipt("tc-serial-early2", "用户短信送达成功"),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert!(redis_exists(pending_key("TENCENT", "tc-serial-early2")).await);
    // 有在途发送时，流水号已回写的日志照常直接更新，不暂存
    let (tc_log, tc_serial) = serials["tencent"].clone();
    let tc_serial = tc_serial.as_str().unwrap().to_string();
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/tencent",
        "application/json",
        &tencent_receipt(&tc_serial, "再次送达"),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    let log = get_log(&app, &admin, tc_log).await;
    assert_eq!(
        (&log["receiveStatus"], &log["apiReceiveMsg"]),
        (&json!(10), &json!("再次送达")),
        "{log}"
    );
    assert!(!redis_exists(pending_key("TENCENT", &tc_serial)).await);
    // 阿里云回执带着腾讯云的在途日志编号：渠道不符，不暂存
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &json!([{
            "phone_number": DELAY_MOBILE, "report_time": "2026-12-05 10:11:12", "success": false,
            "err_code": "X", "err_msg": "x", "biz_id": "tc-serial-early", "out_id": first_id.to_string(),
        }])
        .to_string(),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert!(!redis_exists(pending_key("ALIYUN", "tc-serial-early")).await);
    state.release.notify_one();
    state.release.notify_one();
    let log = wait_receive(second_id).await;
    assert_eq!(log["apiSerialNo"], "tc-serial-early2");
    assert_eq!(log["receiveStatus"], 10, "{log}");
    assert_eq!(log["apiReceiveMsg"], "用户短信送达成功");
    wait_pending_gone(pending_key("TENCENT", "tc-serial-early2")).await;
    let log = wait_log(&app, &admin, first_id).await;
    assert_eq!(log["apiSerialNo"], "tc-serial-early");
    assert_eq!(log["receiveStatus"], 0, "没有回执的在途发送不受影响：{log}");

    // 发送任务应用暂存回执时写库失败（临时触发器）：暂存保留；渠道重推同一回执后直接写入并清掉暂存
    common::create_fail_trigger(
        &app.db,
        RECEIPT_FAIL_TRIGGER,
        "system_sms_log",
        "BEFORE UPDATE",
        &format!("NEW.mobile = '{DELAY_MOBILE2}' AND NEW.receive_status <> OLD.receive_status"),
    )
    .await;
    let retry_id = delayed_send(code("aliyun"), DELAY_MOBILE2).await;
    let retry_callback = json!([{
        "phone_number": DELAY_MOBILE2, "report_time": "2026-12-05 10:11:12", "success": true,
        "err_code": "DELIVERED", "err_msg": "ok", "biz_id": "ali-biz-early2", "out_id": retry_id.to_string(),
    }])
    .to_string();
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &retry_callback,
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    state.release.notify_one();
    let log = wait_log(&app, &admin, retry_id).await;
    assert_eq!(log["apiSerialNo"], "ali-biz-early2");
    tokio::time::sleep(Duration::from_millis(500)).await;
    assert_eq!(get_log(&app, &admin, retry_id).await["receiveStatus"], 0);
    assert!(redis_exists(pending_key("ALIYUN", "ali-biz-early2")).await);
    drop_receipt_fail_trigger(&app).await;
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &retry_callback,
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(get_log(&app, &admin, retry_id).await["receiveStatus"], 10);
    assert!(!redis_exists(pending_key("ALIYUN", "ali-biz-early2")).await);

    // 直接匹配的回调只清掉写库前看到的暂存：入口已有旧暂存，被测回调读过快照、写库被测试持有的行锁挡住时，
    // 换成另一回调写入的较新暂存；放行后较新值保留，MONITOR 记录到的比较删除带的是旧快照、脚本里只 GET 不 DEL
    let retry_key = pending_key("ALIYUN", "ali-biz-early2");
    let redis_get = |key: String| {
        let mut redis = app.redis.clone();
        async move {
            redis::cmd("GET")
                .arg(key)
                .query_async::<Option<String>>(&mut redis)
                .await
                .unwrap()
        }
    };
    let redis_set = |key: String, value: &'static str| {
        let mut redis = app.redis.clone();
        async move {
            redis::cmd("SET")
                .arg(key)
                .arg(value)
                .arg("EX")
                .arg(600)
                .query_async::<()>(&mut redis)
                .await
                .unwrap();
        }
    };
    let retry_callback_with = |err_msg: &str| {
        json!([{
            "phone_number": DELAY_MOBILE2, "report_time": "2026-12-05 10:11:12", "success": true,
            "err_code": "DELIVERED", "err_msg": err_msg, "biz_id": "ali-biz-early2", "out_id": retry_id.to_string(),
        }])
        .to_string()
    };
    redis_set(retry_key.clone(), "older-pending").await;
    let (monitored, monitor) = monitor_key(retry_key.clone()).await;
    let (_holder_db, holder, holder_id) = lock_sms_log(retry_id).await;
    let slow_callback = retry_callback_with("slow");
    let (body, ()) = tokio::join!(
        post_raw(
            &app,
            "/admin-api/system/sms/callback/aliyun",
            "application/json",
            &slow_callback,
        ),
        async {
            wait_receipt_update_blocked(&app.db, holder_id).await;
            assert_eq!(
                redis_get(retry_key.clone()).await.as_deref(),
                Some("older-pending")
            );
            redis_set(retry_key.clone(), "newer-pending").await;
            holder.commit().await.unwrap();
        }
    );
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(
        get_log(&app, &admin, retry_id).await["apiReceiveMsg"],
        "slow"
    );
    assert_eq!(
        redis_get(retry_key.clone()).await.as_deref(),
        Some("newer-pending")
    );
    let commands = wait_compare_delete(&monitored).await;
    monitor.abort();
    assert!(
        commands
            .iter()
            .any(|line| line.contains("EVAL") && line.ends_with("\"older-pending\"")),
        "比较删除应带写库前的快照：{commands:?}"
    );
    assert!(
        commands.iter().any(|line| line.contains(" lua] \"GET\"")),
        "{commands:?}"
    );
    assert!(
        !commands.iter().any(|line| line.contains("\"DEL\"")),
        "较新暂存不应被删除：{commands:?}"
    );
    // 写库失败：暂存保留；写库成功且暂存未变：按快照删除
    common::create_fail_trigger(
        &app.db,
        RECEIPT_FAIL_TRIGGER,
        "system_sms_log",
        "BEFORE UPDATE",
        &format!("NEW.mobile = '{DELAY_MOBILE2}'"),
    )
    .await;
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &retry_callback_with("blocked"),
    )
    .await;
    assert_eq!(body["code"], 500, "{body}");
    assert_eq!(
        redis_get(retry_key.clone()).await.as_deref(),
        Some("newer-pending")
    );
    drop_receipt_fail_trigger(&app).await;
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &retry_callback_with("again"),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(
        get_log(&app, &admin, retry_id).await["apiReceiveMsg"],
        "again"
    );
    assert!(!redis_exists(retry_key.clone()).await);
    // 读暂存快照失败（暂存键不是字符串，GET 报 WRONGTYPE）：接收结果照常写库、回调成功，该键不被删除
    {
        let mut redis = app.redis.clone();
        redis::cmd("RPUSH")
            .arg(&retry_key)
            .arg("not-a-receipt")
            .query_async::<i64>(&mut redis)
            .await
            .unwrap();
    }
    let body = post_raw(
        &app,
        "/admin-api/system/sms/callback/aliyun",
        "application/json",
        &retry_callback_with("snapshot-failed"),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(
        get_log(&app, &admin, retry_id).await["apiReceiveMsg"],
        "snapshot-failed"
    );
    {
        let mut redis = app.redis.clone();
        let items = redis::cmd("LRANGE")
            .arg(&retry_key)
            .arg(0)
            .arg(-1)
            .query_async::<Vec<String>>(&mut redis)
            .await
            .unwrap();
        assert_eq!(items, ["not-a-receipt"]);
        redis::cmd("DEL")
            .arg(&retry_key)
            .query_async::<i64>(&mut redis)
            .await
            .unwrap();
    }

    // 库里的模板参数列表损坏：系统异常，不按空参数发送（Java 反序列化得 null 后 NPE）
    execute(
        &app.db,
        "UPDATE system_sms_template SET params = 'null' WHERE code = ?",
        vec![code("off").into()],
    )
    .await;
    let body = send_sms(
        &app,
        &admin,
        json!({"mobile": SEND_MOBILE, "templateCode": code("off"), "templateParams": {"name": "a"}}),
    )
    .await;
    assert_eq!(body["code"], 500, "{body}");

    // ===== 验证码：发送、登录、错误次数、找回密码、禁用用户、IP 额度 =====
    let ip = random_ip();
    let send_code = |mobile: &str, scene: i32| json!({"mobile": mobile, "scene": scene});
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code("1234", 21),
    )
    .await;
    assert_eq!(body["msg"], "请求参数不正确:手机号格式不正确", "{body}");
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(ADMIN_MOBILE, 6),
    )
    .await;
    assert_eq!(
        body["msg"], "请求参数不正确:必须在指定范围 [1, 2, 3, 4, 5, 21, 22, 23]",
        "{body}"
    );
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code("13912345698", 21),
    )
    .await;
    assert_eq!(body["code"], 1_002_000_007, "{body}");
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(ADMIN_MOBILE, 21),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    let (_, sms_code) = last_code(&app, ADMIN_MOBILE).await;
    assert_eq!(sms_code.len(), 6, "默认 6 位验证码");
    let rows = query(
        &app.db,
        "SELECT id, template_code, template_content, template_params, user_type FROM system_sms_log WHERE mobile = ? ORDER BY id DESC LIMIT 1",
        vec![ADMIN_MOBILE.into()],
    )
    .await;
    let code_log: i64 = rows[0].try_get("", "id").unwrap();
    assert_eq!(
        rows[0].try_get::<String>("", "template_code").unwrap(),
        "admin-sms-login"
    );
    // 日志遮蔽验证码（Rust 有意偏离 Java），渠道收到的是真实验证码
    assert_eq!(
        rows[0].try_get::<String>("", "template_content").unwrap(),
        "您的验证码是******"
    );
    assert_eq!(
        rows[0].try_get::<String>("", "template_params").unwrap(),
        r#"{"code":"******"}"#
    );
    assert_eq!(
        rows[0].try_get::<Option<i16>>("", "user_type").unwrap(),
        None
    );
    let code_log_json = wait_log(&app, &admin, code_log).await;
    assert_eq!(code_log_json["sendStatus"], 10);
    assert!(!code_log_json.to_string().contains(&sms_code));
    let delivered = state
        .captured()
        .into_iter()
        .filter(|captured| captured.path == "/robot/send")
        .any(|captured| captured.body.contains(&format!("code={sms_code}")));
    assert!(delivered, "渠道应收到真实验证码");
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(ADMIN_MOBILE, 21),
    )
    .await;
    assert_eq!(body["code"], 1_002_014_005, "同场景发送过快：{body}");

    let sms_login = |code: &str| json!({"mobile": ADMIN_MOBILE, "code": code});
    let wrong = if sms_code == "000000" {
        "000001"
    } else {
        "000000"
    };
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/sms-login",
        sms_login(wrong),
    )
    .await;
    assert_eq!(body["code"], 1_002_014_000, "{body}");
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/sms-login",
        sms_login(&sms_code),
    )
    .await;
    assert_eq!(body["code"], 0, "{body}");
    assert_eq!(body["data"]["userId"], admin_id);
    let token = body["data"]["accessToken"].as_str().unwrap().to_string();
    let info = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &[
                ("tenant-id", tenant.as_str()),
                ("Authorization", &format!("Bearer {token}")),
            ],
        )
        .await;
    assert_eq!(info["data"]["user"]["id"], admin_id);
    let login_log = query(
        &app.db,
        "SELECT log_type, username, result, user_ip FROM system_login_log WHERE user_id = ? AND tenant_id = ? ORDER BY id DESC LIMIT 1",
        vec![admin_id.into(), tenant_id.into()],
    )
    .await;
    assert_eq!(login_log[0].try_get::<i64>("", "log_type").unwrap(), 103);
    assert_eq!(
        login_log[0].try_get::<String>("", "username").unwrap(),
        ADMIN_MOBILE
    );
    assert_eq!(login_log[0].try_get::<String>("", "user_ip").unwrap(), ip);
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/sms-login",
        sms_login(&sms_code),
    )
    .await;
    assert_eq!(body["code"], 1_002_014_002, "验证码只能用一次：{body}");
    // 认证接口的访问日志删掉验证码（Rust 有意偏离 Java），其它字段照记
    let logs = access_logs(
        &app,
        "/admin-api/system/auth/sms-login",
        "user_ip",
        ip.as_str().into(),
        3,
    )
    .await;
    assert!(logs.len() >= 3, "{logs:?}");
    for (_, params) in &logs {
        assert!(params.contains(ADMIN_MOBILE), "{params}");
        assert!(
            !params.contains(&sms_code) && !params.contains(wrong),
            "{params}"
        );
    }

    // 找回密码场景：错 5 次后，正确的验证码也被拒绝
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(ADMIN_MOBILE, 23),
    )
    .await;
    assert_eq!(body["code"], 0, "不同场景不受发送间隔限制：{body}");
    let (reset_id, reset_code) = last_code(&app, ADMIN_MOBILE).await;
    let reset = |code: &str| json!({"mobile": ADMIN_MOBILE, "code": code, "password": "newpass99"});
    let wrong = if reset_code == "000000" {
        "000001"
    } else {
        "000000"
    };
    for _ in 0..5 {
        let body = auth_post(
            &app,
            &tenant,
            &ip,
            "/admin-api/system/auth/reset-password",
            reset(wrong),
        )
        .await;
        assert_eq!(body["code"], 1_002_014_000, "{body}");
    }
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/reset-password",
        reset(&reset_code),
    )
    .await;
    assert_eq!(body["code"], 1_002_014_006, "{body}");
    assert_eq!(
        redis_count(&app, &format!("sms_code_validate_count:{reset_id}")).await,
        Some(5)
    );
    age_codes(&app, ADMIN_MOBILE, 2).await;
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(ADMIN_MOBILE, 23),
    )
    .await;
    assert_eq!(body["code"], 0, "{body}");
    let (_, reset_code) = last_code(&app, ADMIN_MOBILE).await;
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/reset-password",
        json!({"mobile": "13912345698", "code": reset_code, "password": "newpass99"}),
    )
    .await;
    assert_eq!(body["code"], 1_002_003_010, "{body}");
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/reset-password",
        reset(&reset_code),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(
        login(&app, tenant_id, "rustsmsadm", "pass1234").await["code"],
        1_002_000_000
    );
    assert_eq!(
        login(&app, tenant_id, "rustsmsadm", "newpass99").await["code"],
        0
    );

    // 禁用用户：验证码可发、可用，但登录被拒绝并记失败日志
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(DISABLED_MOBILE, 21),
    )
    .await;
    assert_eq!(body["code"], 0, "{body}");
    let (_, off_code) = last_code(&app, DISABLED_MOBILE).await;
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/sms-login",
        json!({"mobile": DISABLED_MOBILE, "code": off_code}),
    )
    .await;
    assert_eq!(body["code"], 1_002_000_001, "{body}");
    let login_log = query(
        &app.db,
        "SELECT log_type, result FROM system_login_log WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        vec![disabled_id.into()],
    )
    .await;
    assert_eq!(login_log[0].try_get::<i64>("", "log_type").unwrap(), 103);
    assert_eq!(login_log[0].try_get::<i16>("", "result").unwrap(), 20);

    // 找回密码：验证码认领与改密码同一事务（Java @Transactional）。用临时触发器让改密码失败：
    // 返回系统异常、验证码未被消费、密码不变；去掉触发器后同一验证码可以完成找回
    let reset_ip = random_ip();
    let body = auth_post(
        &app,
        &tenant,
        &reset_ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(DISABLED_MOBILE, 23),
    )
    .await;
    assert_eq!(body["code"], 0, "{body}");
    let (fail_id, fail_code) = last_code(&app, DISABLED_MOBILE).await;
    let password_of = |id: i64| {
        let db = app.db.clone();
        async move {
            query(
                &db,
                "SELECT password FROM system_users WHERE id = ?",
                vec![id.into()],
            )
            .await[0]
                .try_get::<String>("", "password")
                .unwrap()
        }
    };
    let before = password_of(disabled_id).await;
    common::create_fail_trigger(
        &app.db,
        RESET_FAIL_TRIGGER,
        "system_users",
        "BEFORE UPDATE",
        &format!("NEW.id = {disabled_id} AND NEW.password <> OLD.password"),
    )
    .await;
    let reset_disabled =
        json!({"mobile": DISABLED_MOBILE, "code": fail_code, "password": "newpass77"});
    let body = auth_post(
        &app,
        &tenant,
        &reset_ip,
        "/admin-api/system/auth/reset-password",
        reset_disabled.clone(),
    )
    .await;
    drop_reset_fail_trigger(&app).await;
    assert_eq!(body["code"], 500, "{body}");
    let used = query(
        &app.db,
        "SELECT used FROM system_sms_code WHERE id = ?",
        vec![fail_id.into()],
    )
    .await;
    assert_eq!(
        used[0].try_get::<i16>("", "used").unwrap(),
        0,
        "回滚后验证码未消费"
    );
    assert_eq!(password_of(disabled_id).await, before);
    let body = auth_post(
        &app,
        &tenant,
        &reset_ip,
        "/admin-api/system/auth/reset-password",
        reset_disabled,
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_ne!(password_of(disabled_id).await, before);
    // 越过发送间隔，供下面的每日上限用例继续发送；往前挪 2 分钟后最新一条仍须是「今天」
    stay_in_period(DAY, TimeDelta::minutes(3), TimeDelta::minutes(1)).await;
    backdate_codes(&app, DISABLED_MOBILE, 2).await;

    // 每日上限按手机号计（不分场景）
    let (last_id, _) = last_code(&app, DISABLED_MOBILE).await;
    execute(
        &app.db,
        "UPDATE system_sms_code SET today_index = 10 WHERE id = ?",
        vec![last_id.into()],
    )
    .await;
    let body = auth_post(
        &app,
        &tenant,
        &ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(DISABLED_MOBILE, 23),
    )
    .await;
    assert_eq!(body["code"], 1_002_014_004, "{body}");

    // IP 每小时上限（本测试配置为 4）：第 5 次被拒，且归还已占用的当日额度。5 次发送须在同一小时内
    stay_in_period(HOUR, TimeDelta::zero(), TimeDelta::minutes(1)).await;
    let limit_ip = random_ip();
    for mobile in &LIMIT_MOBILES[..4] {
        let body = auth_post(
            &app,
            &tenant,
            &limit_ip,
            "/admin-api/system/auth/send-sms-code",
            send_code(mobile, 21),
        )
        .await;
        assert_eq!(body["code"], 0, "{body}");
    }
    let body = auth_post(
        &app,
        &tenant,
        &limit_ip,
        "/admin-api/system/auth/send-sms-code",
        send_code(LIMIT_MOBILES[4], 21),
    )
    .await;
    assert_eq!(body["code"], 1_002_014_008, "{body}");
    assert_eq!(ip_day_total(&app, &limit_ip).await, 4);
    assert!(
        query(
            &app.db,
            "SELECT id FROM system_sms_code WHERE mobile = ?",
            vec![LIMIT_MOBILES[4].into()],
        )
        .await
        .is_empty(),
        "超限时不生成验证码"
    );

    // ===== 删除 =====
    let body = app
        .send(
            Method::DELETE,
            &format!(
                "/admin-api/system/sms-template/delete?id={}",
                template_ids["off"]
            ),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let body = app
        .send(
            Method::DELETE,
            &format!(
                "/admin-api/system/sms-template/delete?id={}",
                template_ids["off"]
            ),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 1_002_012_000, "{body}");
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/sms-channel/delete-list?ids={disabled_channel}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let body = app
        .get(
            &format!("/admin-api/system/sms-channel/get?id={disabled_channel}"),
            &admin.headers(),
        )
        .await;
    assert!(body["data"].is_null());

    cleanup(&app).await;
    fixture.cleanup(&app.db).await;
}

/// 找回密码只用一条数据库连接也能完成：验证码查询、认领与改密都在同一事务的连接上，
/// 事务打开期间不再从连接池另借连接（否则在单连接池上等待超时）。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL 与 YUDAO_TEST_REDIS_URL"]
async fn reset_password_on_single_connection_pool() {
    const MOBILE: &str = "13912345695";
    let mut app = TestApp::new().await;
    let setup = app.db.clone();
    // 前缀与主用例的 "sms" 不重叠：两个用例默认并行，清理按前缀匹配
    let fixture = Fixture::new("onesms");
    fixture.cleanup(&setup).await;
    execute(
        &setup,
        "DELETE FROM system_sms_code WHERE mobile = ?",
        vec![MOBILE.into()],
    )
    .await;
    let tenant_id = fixture.tenant(&setup, "a", 0, "2099-01-01 00:00:00").await;
    let user_id = fixture
        .user(&setup, tenant_id, "rustsmsone", "pass1234", 0)
        .await;
    execute(
        &setup,
        "UPDATE system_users SET mobile = ? WHERE id = ?",
        vec![MOBILE.into(), user_id.into()],
    )
    .await;
    let now = yudao_framework::common::util::time::now();
    execute(
        &setup,
        "INSERT INTO system_sms_code (mobile, code, create_ip, scene, today_index, used, create_time, update_time, tenant_id) \
         VALUES (?, '246810', '127.0.0.1', 23, 1, 0, ?, ?, ?)",
        vec![MOBILE.into(), now.into(), now.into(), tenant_id.into()],
    )
    .await;

    let url = std::env::var("YUDAO_TEST_DATABASE_URL").unwrap();
    let mut options = sea_orm::ConnectOptions::new(url);
    options
        .max_connections(1)
        .min_connections(1)
        .acquire_timeout(Duration::from_secs(3))
        .sqlx_logging(false);
    app.db = sea_orm::Database::connect(options).await.unwrap();
    let body = auth_post(
        &app,
        &tenant_id.to_string(),
        &random_ip(),
        "/admin-api/system/auth/reset-password",
        json!({"mobile": MOBILE, "code": "246810", "password": "newpass99"}),
    )
    .await;
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    let rows = query(
        &setup,
        "SELECT used FROM system_sms_code WHERE mobile = ?",
        vec![MOBILE.into()],
    )
    .await;
    assert_eq!(rows[0].try_get::<i16>("", "used").unwrap(), 1);
    assert_eq!(
        login(&app, tenant_id, "rustsmsone", "newpass99").await["code"],
        0
    );

    execute(
        &setup,
        "DELETE FROM system_sms_code WHERE mobile = ?",
        vec![MOBILE.into()],
    )
    .await;
    fixture.cleanup(&setup).await;
}

/// 验证码绑定签发租户（Rust 有意偏离 Java `@TenantIgnore`）：同一手机号在两个租户各有管理员，
/// 本租户签发的验证码只能在本租户登录、找回密码；另一租户使用时与不存在同样报 1_002_014_000，不占用错误
/// 次数、不认领、不改密码；旧行（`tenant_id` 为 0）在任何租户都不通过。发送间隔、每日条数与 IP 额度仍按
/// 手机号、IP 跨租户计算，不因绑定而放宽。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL 与 YUDAO_TEST_REDIS_URL"]
async fn sms_code_is_bound_to_issuing_tenant() {
    const MOBILE: &str = "13912345681";
    let state = MockState::default();
    let mock = start_mock(state.clone()).await;
    let mut app = TestApp::new().await;
    app.config.sms_api_base_override = Some(format!("http://{mock}"));
    let seed = query(
        &app.db,
        "SELECT api_key, api_secret FROM system_sms_channel WHERE id = 4 AND deleted = 0",
        vec![],
    )
    .await;
    state.ding_secrets.lock().unwrap().insert(
        seed[0].try_get("", "api_key").unwrap(),
        seed[0].try_get("", "api_secret").unwrap(),
    );
    let clean_codes = || {
        let db = app.db.clone();
        async move {
            for table in ["system_sms_code", "system_sms_log"] {
                execute(
                    &db,
                    &format!("DELETE FROM {table} WHERE mobile = ?"),
                    vec![MOBILE.into()],
                )
                .await;
            }
        }
    };
    // 前缀不与其它用例重叠：同一测试二进制里的用例默认并行，清理按前缀匹配
    let fixture = Fixture::new("tenantsms");
    fixture.cleanup(&app.db).await;
    clean_codes().await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let (a, b) = (tenant_a.to_string(), tenant_b.to_string());
    let mut users = Vec::new();
    for (tenant_id, username) in [(tenant_a, "rustsmsta"), (tenant_b, "rustsmstb")] {
        let id = fixture
            .user(&app.db, tenant_id, username, "pass1234", 0)
            .await;
        execute(
            &app.db,
            "UPDATE system_users SET mobile = ? WHERE id = ?",
            vec![MOBILE.into(), id.into()],
        )
        .await;
        users.push(id);
    }
    let (user_a, user_b) = (users[0], users[1]);
    let ip = random_ip();
    let send = |tenant: &str, scene: i32| {
        let (app, tenant, ip) = (&app, tenant.to_string(), ip.clone());
        async move {
            auth_post(
                app,
                &tenant,
                &ip,
                "/admin-api/system/auth/send-sms-code",
                json!({"mobile": MOBILE, "scene": scene}),
            )
            .await
        }
    };
    let sms_login = |tenant: &str, code: &str| {
        let (app, tenant, ip) = (&app, tenant.to_string(), ip.clone());
        let body = json!({"mobile": MOBILE, "code": code});
        async move { auth_post(app, &tenant, &ip, "/admin-api/system/auth/sms-login", body).await }
    };
    let reset = |tenant: &str, code: &str| {
        let (app, tenant, ip) = (&app, tenant.to_string(), ip.clone());
        let body = json!({"mobile": MOBILE, "code": code, "password": "newpass99"});
        async move {
            auth_post(
                app,
                &tenant,
                &ip,
                "/admin-api/system/auth/reset-password",
                body,
            )
            .await
        }
    };
    let row = |id: i64| {
        let db = app.db.clone();
        async move {
            let rows = query(
                &db,
                "SELECT tenant_id, used FROM system_sms_code WHERE id = ?",
                vec![id.into()],
            )
            .await;
            (
                common::get_int(&rows[0], "tenant_id").unwrap(),
                common::get_int(&rows[0], "used").unwrap(),
            )
        }
    };
    let not_found = json!({"code": 1_002_014_000, "data": null, "msg": "验证码不存在"});

    // 租户 A 签发登录验证码：写入 A 的编号，渠道收到原值
    assert_eq!(send(&a, 21).await["code"], 0);
    let (login_id, login_code) = last_code(&app, MOBILE).await;
    assert_eq!(row(login_id).await, (tenant_a, 0));
    let delivered = || {
        let state = state.clone();
        async move {
            for _ in 0..100 {
                if state
                    .captured()
                    .iter()
                    .any(|captured| captured.path == "/robot/send")
                {
                    return;
                }
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
            panic!("5 秒内渠道没有收到验证码短信");
        }
    };
    delivered().await;
    assert!(
        state
            .captured()
            .iter()
            .any(|captured| captured.body.contains(&format!("code={login_code}")))
    );
    // 租户 B（同一手机号也有管理员）用它登录：与不存在相同，且不占用 A 的错误次数、不认领
    assert_eq!(sms_login(&b, &login_code).await, not_found);
    assert_eq!(
        redis_count(&app, &format!("sms_code_validate_count:{login_id}")).await,
        None
    );
    assert_eq!(row(login_id).await, (tenant_a, 0));
    // 同一手机号、场景的发送间隔跨租户计算：B 立即再发被拒
    assert_eq!(send(&b, 21).await["code"], 1_002_014_005);
    // A 照常使用
    let body = sms_login(&a, &login_code).await;
    assert_eq!(body["code"], 0, "{body}");
    assert_eq!(body["data"]["userId"], user_a);
    assert_eq!(row(login_id).await, (tenant_a, 1));

    // 找回密码：A 签发，B 使用被拒且 B 的密码不变、验证码未消费；A 使用成功
    assert_eq!(send(&a, 23).await["code"], 0);
    let (reset_id, reset_code) = last_code(&app, MOBILE).await;
    assert_eq!(reset(&b, &reset_code).await, not_found);
    assert_eq!(row(reset_id).await, (tenant_a, 0));
    assert_eq!(
        login(&app, tenant_b, "rustsmstb", "pass1234").await["code"],
        0
    );
    assert_eq!(
        reset(&a, &reset_code).await,
        json!({"code": 0, "data": true, "msg": ""})
    );
    assert_eq!(row(reset_id).await, (tenant_a, 1));
    assert_eq!(
        login(&app, tenant_a, "rustsmsta", "newpass99").await["code"],
        0
    );

    // B 签发后成为该手机号、场景的最新一条：A 不能用 B 的验证码，B 可以
    age_codes(&app, MOBILE, 2).await;
    assert_eq!(send(&b, 21).await["code"], 0);
    let (b_id, b_code) = last_code(&app, MOBILE).await;
    assert_eq!(row(b_id).await, (tenant_b, 0));
    assert_eq!(sms_login(&a, &b_code).await, not_found);
    let body = sms_login(&b, &b_code).await;
    assert_eq!(body["code"], 0, "{body}");
    assert_eq!(body["data"]["userId"], user_b);

    // 旧行：tenant_id 为 0（Java 与旧版 Rust 写入），在 A、B 都不通过，也不被认领。它是该手机号最新一条且
    // 当日序号已到上限 10，供下面的每日条数用例；之前各条挪到间隔之外，插入与发送须在同一天
    backdate_codes(&app, MOBILE, 2).await;
    stay_in_period(DAY, TimeDelta::zero(), TimeDelta::minutes(1)).await;
    let now = yudao_framework::common::util::time::now();
    let legacy = execute(
        &app.db,
        "INSERT INTO system_sms_code (mobile, code, create_ip, scene, today_index, used, create_time, update_time) \
         VALUES (?, '135790', '127.0.0.1', 21, 10, 0, ?, ?)",
        vec![MOBILE.into(), now.into(), now.into()],
    )
    .await
    .last_insert_id();
    let legacy = i64::try_from(legacy).unwrap();
    assert_eq!(row(legacy).await, (0, 0));
    for tenant in [&a, &b] {
        assert_eq!(sms_login(tenant, "135790").await, not_found);
    }
    assert_eq!(row(legacy).await, (0, 0));

    // 每日条数按手机号跨租户计算（最新一条是旧行）；IP 当日额度累计两个租户的发送（A 两次、B 一次）
    assert_eq!(ip_day_total(&app, &ip).await, 3);
    assert_eq!(send(&a, 23).await["code"], 1_002_014_004);
    assert_eq!(send(&b, 23).await["code"], 1_002_014_004);

    clean_codes().await;
    fixture.cleanup(&app.db).await;
}
