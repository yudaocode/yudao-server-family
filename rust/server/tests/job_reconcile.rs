//! 定时任务的内存调度与 `infra_job` 一致：并发暂停/开启/修改/删除后收敛到库表状态、旧调度不复活，
//! 启动时跳过未注册的处理器，「同步」移除库里已删除的任务、未注册的处理器照常调度（同 Java），
//! 修改时处理器名不能与其它任务重复。

mod common;

use axum::http::Method;
use common::{Fixture, TestApp, execute, query};
use serde_json::{Value as Json, json};

struct Admin {
    headers: Vec<(String, String)>,
}

impl Admin {
    async fn send(&self, app: &TestApp, method: Method, uri: &str, body: Option<Json>) -> Json {
        let headers: Vec<(&str, &str)> = self
            .headers
            .iter()
            .map(|(k, v)| (k.as_str(), v.as_str()))
            .collect();
        app.send(method, uri, &headers, body.as_ref()).await
    }
}

async fn insert_job(app: &TestApp, name: &str, status: i16, handler: &str) -> i64 {
    let result = execute(
        &app.db,
        "INSERT INTO infra_job (name, status, handler_name, cron_expression, retry_count, retry_interval, monitor_timeout) \
         VALUES (?, ?, ?, '0 0 3 * * ?', 0, 0, 0)",
        vec![name.into(), status.into(), handler.into()],
    )
    .await;
    i64::try_from(result.last_insert_id()).unwrap()
}

/// 库表状态：`None` 表示已删除。
async fn db_status(app: &TestApp, id: i64) -> Option<i16> {
    query(
        &app.db,
        "SELECT status FROM infra_job WHERE id = ? AND deleted = 0",
        vec![id.into()],
    )
    .await
    .first()
    .map(|row| row.try_get_by_index::<i16>(0).unwrap())
}

fn scheduled(app: &TestApp, id: i64) -> bool {
    app.scheduler
        .as_ref()
        .unwrap()
        .scheduled_ids()
        .contains(&id)
}

async fn assert_consistent(app: &TestApp, id: i64) {
    let status = db_status(app, id).await;
    assert_eq!(
        scheduled(app, id),
        status == Some(1),
        "任务 {id} 库表状态 {status:?} 与内存调度不一致"
    );
}

async fn cleanup(app: &TestApp) {
    execute(
        &app.db,
        "DELETE FROM infra_job WHERE name LIKE 'rust-it 协调%'",
        vec![],
    )
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn schedule_follows_table_under_concurrency_and_sync() {
    let mut app = TestApp::new().await;
    app.serve(yudao_server::AppOptions::default()).await;
    let fixture = Fixture::new("jobrec");
    fixture.cleanup(&app.db).await;
    cleanup(&app).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let user = fixture
        .user(&app.db, tenant, "rustjobrecon", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    let login = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &tenant.to_string())],
            &json!({"username": "rustjobrecon", "password": "pass1234"}),
        )
        .await;
    let token = login["data"]["accessToken"].as_str().unwrap();
    let admin = Admin {
        headers: vec![
            ("tenant-id".into(), tenant.to_string()),
            ("Authorization".into(), format!("Bearer {token}")),
        ],
    };

    let busy = insert_job(&app, "rust-it 协调 并发", 1, "demoJob").await;
    let doomed = insert_job(&app, "rust-it 协调 删除", 1, "demoJob").await;
    let stale = insert_job(&app, "rust-it 协调 库删", 1, "demoJob").await;
    let unknown = insert_job(&app, "rust-it 协调 未知", 1, "rustItUnknownJob").await;
    let other = insert_job(&app, "rust-it 协调 改名", 1, "jobLogCleanJob").await;
    // 启动：处理器未注册的开启任务跳过（Java 启动只恢复 Quartz 存储里已有的任务）
    app.scheduler.as_ref().unwrap().start().await.unwrap();
    for id in [busy, doomed, stale, other] {
        assert!(scheduled(&app, id), "启动后应调度 {id}");
    }
    assert!(!scheduled(&app, unknown), "启动时跳过未注册的处理器");
    let body = admin
        .send(&app, Method::POST, "/admin-api/infra/job/sync", None)
        .await;
    assert_eq!(body["code"], 0, "{body}");
    // 「同步」：未注册的处理器与 Java Quartz 一样照常调度（到点写失败日志，batch_c 覆盖）
    for id in [busy, doomed, stale, other, unknown] {
        assert!(scheduled(&app, id), "同步后应调度 {id}");
    }

    // 1. 并发暂停、开启、修改：每轮结束后内存调度与库表一致
    let update = |cron: &str| {
        json!({"id": busy, "name": "rust-it 协调 并发", "handlerName": "demoJob",
               "cronExpression": cron, "retryCount": 0, "retryInterval": 0})
    };
    for round in 0..8 {
        let stop = format!("/admin-api/infra/job/update-status?id={busy}&status=2");
        let start = format!("/admin-api/infra/job/update-status?id={busy}&status=1");
        let cron = format!("0 {round} 3 * * ?");
        let (a, b, c, d) = tokio::join!(
            admin.send(&app, Method::PUT, &stop, None),
            admin.send(&app, Method::PUT, &start, None),
            admin.send(
                &app,
                Method::PUT,
                "/admin-api/infra/job/update",
                Some(update(&cron))
            ),
            admin.send(&app, Method::PUT, &stop, None),
        );
        for body in [a, b, c, d] {
            // 状态相同、非开启时修改等业务错误都可能出现，但不能是系统异常
            assert_ne!(body["code"], 500, "{body}");
        }
        assert_consistent(&app, busy).await;
    }

    // 2. 并发删除与修改：删除后不再调度
    let delete = format!("/admin-api/infra/job/delete?id={doomed}");
    let (a, b) = tokio::join!(
        admin.send(&app, Method::DELETE, &delete, None),
        admin.send(
            &app,
            Method::PUT,
            "/admin-api/infra/job/update",
            Some(
                json!({"id": doomed, "name": "rust-it 协调 删除", "handlerName": "demoJob",
                        "cronExpression": "0 0 5 * * ?", "retryCount": 0, "retryInterval": 0})
            )
        ),
    );
    assert_eq!(a["code"], 0, "{a}");
    assert_ne!(b["code"], 500, "{b}");
    assert_eq!(db_status(&app, doomed).await, None);
    assert!(!scheduled(&app, doomed), "删除后的任务不能复活");

    // 3. 直接在库里删除：同步后停止调度
    execute(
        &app.db,
        "UPDATE infra_job SET deleted = 1 WHERE id = ?",
        vec![stale.into()],
    )
    .await;
    assert!(scheduled(&app, stale));
    let body = admin
        .send(&app, Method::POST, "/admin-api/infra/job/sync", None)
        .await;
    assert_eq!(body["code"], 0, "{body}");
    assert!(!scheduled(&app, stale), "库里已删除的任务同步后停止调度");

    // 4. 修改时处理器名不能与其它任务重复；不改名照常修改
    let renamed = |handler: &str| {
        json!({"id": other, "name": "rust-it 协调 改名", "handlerName": handler,
               "cronExpression": "0 0 4 * * ?", "retryCount": 0, "retryInterval": 0})
    };
    let body = admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/infra/job/update",
            Some(renamed("demoJob")),
        )
        .await;
    assert_eq!(
        (body["code"].as_i64(), body["msg"].as_str()),
        (Some(1_001_001_001), Some("定时任务的处理器已经存在")),
        "{body}"
    );
    let body = admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/infra/job/update",
            Some(renamed("jobLogCleanJob")),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    assert_consistent(&app, other).await;

    cleanup(&app).await;
    fixture.cleanup(&app.db).await;
}
