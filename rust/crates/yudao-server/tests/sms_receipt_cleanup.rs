//! 短信回调写库成功后清理暂存失败时，同一批的其余回执照常写入、回调成功，暂存保留到过期。
//!
//! 用 `ACL SETUSER default -eval -evalsha` 让专用测试 Redis 拒绝比较删除脚本（`GET`、`SETEX` 仍可用），
//! 结束时恢复；`CLIENT PAUSE .. WRITE` 让回执侧暂存的 `SETEX` 停住，期间回写流水号，使暂存后的重查命中。
//! 单独一个测试二进制，避免与其它用例同时改动 Redis 权限与暂停状态。

mod common;

use std::time::Duration;

use axum::http::{Method, header};
use serde_json::{Value as Json, json};

use common::{TestApp, execute, get_int, query};

async fn post_aliyun(app: &TestApp, body: &str) -> Json {
    let request = axum::http::Request::builder()
        .method(Method::POST)
        .uri("/admin-api/system/sms/callback/aliyun")
        .header(header::CONTENT_TYPE, "application/json")
        .body(axum::body::Body::from(body.to_string()))
        .unwrap();
    app.call(request).await
}

async fn insert_log(app: &TestApp, mobile: &str, serial: Option<&str>) -> i64 {
    let send_status = if serial.is_some() { 10 } else { 0 };
    execute(
        &app.db,
        "INSERT INTO system_sms_log (channel_id, channel_code, template_id, template_code, template_type, \
         template_content, template_params, api_template_id, mobile, send_status, api_serial_no, deleted) \
         VALUES (0, 'ALIYUN', 0, 'rust-it-cleanup', 1, '', '{}', 'x', ?, ?, ?, b'0')",
        vec![mobile.into(), send_status.into(), serial.map(str::to_owned).into()],
    )
    .await;
    let rows = query(
        &app.db,
        "SELECT id FROM system_sms_log WHERE mobile = ? AND template_code = 'rust-it-cleanup'",
        vec![mobile.into()],
    )
    .await;
    get_int(&rows[0], "id").unwrap()
}

/// 日志的接收状态与说明。
async fn receive_of(app: &TestApp, log_id: i64) -> (i64, Option<String>) {
    let rows = query(
        &app.db,
        "SELECT receive_status, api_receive_msg FROM system_sms_log WHERE id = ?",
        vec![log_id.into()],
    )
    .await;
    (
        get_int(&rows[0], "receive_status").unwrap(),
        rows[0].try_get("", "api_receive_msg").unwrap(),
    )
}

async fn cleanup(app: &TestApp, mobiles: &[String]) {
    for mobile in mobiles {
        execute(
            &app.db,
            "DELETE FROM system_sms_log WHERE mobile = ? AND template_code = 'rust-it-cleanup'",
            vec![mobile.as_str().into()],
        )
        .await;
    }
}

async fn acl_scripts(admin: &mut yudao_framework::redis::RedisConnection, rule: &[&str]) {
    let _: () = redis::cmd("ACL")
        .arg("SETUSER")
        .arg("default")
        .arg(rule)
        .query_async(admin)
        .await
        .unwrap();
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn receipt_batch_continues_when_cleanup_after_apply_fails() {
    let app = TestApp::new().await;
    // 管理命令另开连接：应用的连接在 CLIENT PAUSE 期间会停在 SETEX 上
    let mut admin = common::connect_redis().await;
    let suffix = format!("{:08}", rand_suffix());
    let mobiles: Vec<String> = ["1", "2", "3"]
        .iter()
        .map(|n| format!("13{n}{suffix}"))
        .collect();
    let serial = |n: &str| format!("rust-it-cleanup-{n}-{suffix}");
    let key = |n: &str| format!("sms_receive_pending:ALIYUN:{}", serial(n));
    cleanup(&app, &mobiles).await;

    // 1：在途发送（INIT、没有流水号），回执走暂存后重查；2、3：流水号已回写，直接匹配且有旧暂存
    let early = insert_log(&app, &mobiles[0], None).await;
    let matched = insert_log(&app, &mobiles[1], Some(&serial("2"))).await;
    let last = insert_log(&app, &mobiles[2], Some(&serial("3"))).await;
    for n in ["2", "3"] {
        let _: () = redis::cmd("SET")
            .arg(key(n))
            .arg(format!("older-{n}"))
            .arg("EX")
            .arg(600)
            .query_async(&mut admin)
            .await
            .unwrap();
    }
    let receipt = |log_id: i64, n: &str, msg: &str| {
        json!({
            "phone_number": "13800000000", "report_time": "2026-12-06 10:11:12", "success": true,
            "err_code": "DELIVERED", "err_msg": msg, "biz_id": serial(n), "out_id": log_id.to_string(),
        })
    };
    let batch = json!([
        receipt(early, "1", "first"),
        receipt(matched, "2", "second"),
        receipt(last, "3", "third"),
    ])
    .to_string();

    acl_scripts(&mut admin, &["-eval", "-evalsha"]).await;
    let probe: redis::RedisResult<i64> = redis::cmd("EVAL")
        .arg("return 1")
        .arg(0)
        .query_async(&mut admin)
        .await;
    let _: () = redis::cmd("CLIENT")
        .arg("PAUSE")
        .arg(10_000)
        .arg("WRITE")
        .query_async(&mut admin)
        .await
        .unwrap();
    let (body, paused_setex) = tokio::join!(post_aliyun(&app, &batch), async {
        // 等第 1 条回执的暂存 SETEX 被暂停（此时已按 INIT 判为在途），再回写流水号并放行
        let mut seen = false;
        for _ in 0..200 {
            let clients: String = redis::cmd("CLIENT")
                .arg("LIST")
                .query_async(&mut admin)
                .await
                .unwrap();
            let blocked_setex = |line: &str| {
                let mut fields = line.split_whitespace();
                let flags = fields.clone().find_map(|f| f.strip_prefix("flags="));
                flags.is_some_and(|f| f.contains('b')) && fields.any(|f| f == "cmd=setex")
            };
            if clients.lines().any(blocked_setex) {
                seen = true;
                break;
            }
            tokio::time::sleep(Duration::from_millis(25)).await;
        }
        execute(
            &app.db,
            "UPDATE system_sms_log SET send_status = 10, api_serial_no = ? WHERE id = ?",
            vec![serial("1").into(), early.into()],
        )
        .await;
        let _: () = redis::cmd("CLIENT")
            .arg("UNPAUSE")
            .query_async(&mut admin)
            .await
            .unwrap();
        seen
    });
    acl_scripts(&mut admin, &["+eval", "+evalsha"]).await;

    let mut kept = Vec::new();
    for n in ["1", "2", "3"] {
        let value: Option<String> = redis::cmd("GET")
            .arg(key(n))
            .query_async(&mut admin)
            .await
            .unwrap();
        let ttl: i64 = redis::cmd("TTL")
            .arg(key(n))
            .query_async(&mut admin)
            .await
            .unwrap();
        kept.push((value, ttl));
    }
    let receives = [
        receive_of(&app, early).await,
        receive_of(&app, matched).await,
        receive_of(&app, last).await,
    ];

    // Redis 恢复后，同一回执再推一次：比较删除照常清掉暂存
    let again = post_aliyun(&app, &json!([receipt(matched, "2", "again")]).to_string()).await;
    let cleared: i64 = redis::cmd("EXISTS")
        .arg(key("2"))
        .query_async(&mut admin)
        .await
        .unwrap();
    for n in ["1", "3"] {
        let _: i64 = redis::cmd("DEL")
            .arg(key(n))
            .query_async(&mut admin)
            .await
            .unwrap();
    }
    cleanup(&app, &mobiles).await;

    let probe = probe.expect_err("Redis 应拒绝脚本");
    assert_eq!(probe.code(), Some("NOPERM"), "{probe:?}");
    assert!(paused_setex, "第 1 条回执应在暂存 SETEX 时被暂停");
    assert_eq!(body, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(
        receives,
        [
            (10, Some("first".to_string())),
            (10, Some("second".to_string())),
            (10, Some("third".to_string())),
        ],
        "清理失败后同一批其余回执照常写入"
    );
    assert!(
        kept[0]
            .0
            .as_deref()
            .is_some_and(|v| v.contains("\"first\"")),
        "{kept:?}"
    );
    assert_eq!(kept[1].0.as_deref(), Some("older-2"));
    assert_eq!(kept[2].0.as_deref(), Some("older-3"));
    assert!(
        kept.iter().all(|(_, ttl)| (1..=600).contains(ttl)),
        "暂存保留并按原 TTL 过期：{kept:?}"
    );
    assert_eq!(again, json!({"code": 0, "data": true, "msg": ""}));
    assert_eq!(cleared, 0, "Redis 恢复后按快照清理暂存");
}

/// 本轮键名与手机号的随机后缀（8 位数字）。
fn rand_suffix() -> u64 {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .subsec_nanos();
    u64::from(nanos) % 100_000_000
}
