//! DB 文件存储的并发一致性：同路径“删除旧记录”与“上传新记录”并发时，新记录的内容不能被一起
//! 标记删除；不同 DB 配置的删除并发执行不死锁。只需要 `YUDAO_TEST_DATABASE_URL` / `YUDAO_TEST_REDIS_URL`。

mod common;

use axum::body::Body;
use axum::http::{Method, Request, StatusCode, header};
use common::{SEED_ADMIN, SEED_TENANT_ID, TestApp, execute, query};
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};

const DOMAIN: &str = "http://127.0.0.1:48080";
const TAG: &str = "rust-fsc";
const ROUNDS: u8 = 20;

/// 1x1 PNG；末尾追加的字节不影响类型识别，用来区分每次上传的内容。
const PNG: &[u8] = &[
    0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x06, 0x00, 0x00, 0x00, 0x1F, 0x15, 0xC4,
    0x89, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9C, 0x63, 0xF8, 0xCF, 0xC0, 0xF0,
    0x1F, 0x00, 0x05, 0x00, 0x01, 0xFF, 0x89, 0x99, 0x3D, 0x1D, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45,
    0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
];

fn content(tag: u8, round: u8) -> Vec<u8> {
    let mut bytes = PNG.to_vec();
    bytes.extend_from_slice(&[tag, round]);
    bytes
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

async fn login(app: &TestApp) -> Session {
    let tenant = SEED_TENANT_ID.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": SEED_ADMIN.0, "password": SEED_ADMIN.1}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    Session {
        tenant,
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    }
}

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

async fn upload(app: &TestApp, session: &Session, name: &str, bytes: &[u8]) -> Json {
    let boundary = "----rustfscboundary";
    let mut body = Vec::new();
    body.extend_from_slice(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        )
        .as_bytes(),
    );
    body.extend_from_slice(bytes);
    body.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
    let request = Request::post("/admin-api/infra/file/upload")
        .header("tenant-id", &session.tenant)
        .header(header::AUTHORIZATION, &session.auth)
        .header(
            header::CONTENT_TYPE,
            format!("multipart/form-data; boundary={boundary}"),
        )
        .body(Body::from(body))
        .unwrap();
    app.call(request).await
}

async fn delete_file(app: &TestApp, session: &Session, id: i64) -> Json {
    app.send(
        Method::DELETE,
        &format!("/admin-api/infra/file/delete?id={id}"),
        &session.headers(),
        None,
    )
    .await
}

async fn create_db_config(app: &TestApp, session: &Session, name: &str) -> i64 {
    let body = app
        .send(
            Method::POST,
            "/admin-api/infra/file-config/create",
            &session.headers(),
            Some(&json!({"name": format!("{TAG} {name}"), "storage": 1, "config": {"domain": DOMAIN}})),
        )
        .await;
    let id = ok(&body);
    id.as_i64()
        .or_else(|| id.as_str().and_then(|id| id.parse().ok()))
        .unwrap()
}

async fn set_master(app: &TestApp, session: &Session, id: i64) {
    ok(&app
        .send(
            Method::PUT,
            &format!("/admin-api/infra/file-config/update-master?id={id}"),
            &session.headers(),
            Some(&json!({})),
        )
        .await);
}

/// 在用记录：`(id, url)`。
async fn alive_files(db: &DatabaseConnection, config_id: i64, path: &str) -> Vec<(i64, String)> {
    query(
        db,
        "SELECT id, url FROM infra_file WHERE config_id = ? AND path = ? AND deleted = 0 ORDER BY id",
        vec![config_id.into(), path.into()],
    )
    .await
    .iter()
    .map(|row| {
        (
            row.try_get::<i64>("", "id").unwrap(),
            row.try_get::<String>("", "url").unwrap(),
        )
    })
    .collect()
}

async fn download(app: &TestApp, url: &str) -> Option<Vec<u8>> {
    let path = url.strip_prefix(DOMAIN).expect("DB 存储的地址");
    let (status, headers, bytes) = app
        .raw(Request::get(path).body(Body::empty()).unwrap())
        .await;
    if status == StatusCode::NOT_FOUND {
        return None;
    }
    assert_eq!(status, StatusCode::OK);
    let kind = headers[header::CONTENT_TYPE].to_str().unwrap();
    assert!(!kind.starts_with("application/json"), "{kind}");
    Some(bytes)
}

async fn cleanup(db: &DatabaseConnection) {
    for table in ["infra_file_content", "infra_file"] {
        execute(
            db,
            &format!(
                "DELETE FROM {table} WHERE config_id IN (SELECT id FROM infra_file_config WHERE name LIKE '{TAG}%')"
            ),
            vec![],
        )
        .await;
    }
    execute(
        db,
        &format!("DELETE FROM infra_file_config WHERE name LIKE '{TAG}%'"),
        vec![],
    )
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn db_storage_same_path_upload_and_delete_stay_consistent() {
    let app = TestApp::new().await;
    let db = &app.db;
    let admin = login(&app).await;
    let original_master: Option<i64> = query(
        db,
        &format!(
            "SELECT id FROM infra_file_config WHERE master = TRUE AND deleted = 0 AND name NOT LIKE '{TAG}%'"
        ),
        vec![],
    )
    .await
    .first()
    .map(|row| row.try_get::<i64>("", "id").unwrap());
    cleanup(db).await;
    let date = yudao_framework::common::util::time::now()
        .format("%Y%m%d")
        .to_string();

    // 1. 同路径：删除旧记录与上传新记录并发，结束后唯一的在用记录能读到新内容
    let config = create_db_config(&app, &admin, "db").await;
    set_master(&app, &admin, config).await;
    for round in 0..ROUNDS {
        let name = format!("并发{round}.png");
        let path = format!("{date}/{name}");
        ok(&upload(&app, &admin, &name, &content(1, round)).await);
        let old = alive_files(db, config, &path).await;
        assert_eq!(old.len(), 1, "{old:?}");
        let fresh = content(2, round);
        let (deleted, uploaded) = tokio::join!(
            delete_file(&app, &admin, old[0].0),
            upload(&app, &admin, &name, &fresh),
        );
        ok(&deleted);
        ok(&uploaded);
        let alive = alive_files(db, config, &path).await;
        assert_eq!(alive.len(), 1, "第 {round} 轮: {alive:?}");
        assert_ne!(alive[0].0, old[0].0);
        assert_eq!(
            download(&app, &alive[0].1).await.as_deref(),
            Some(fresh.as_slice()),
            "第 {round} 轮：新记录的内容被删除"
        );
    }

    // 2. 两个 DB 配置的删除并发执行：都成功（不死锁），内容随之删除
    let other = create_db_config(&app, &admin, "db-other").await;
    for round in 0..ROUNDS {
        set_master(&app, &admin, config).await;
        let first_url =
            ok(&upload(&app, &admin, &format!("甲{round}.png"), &content(3, round)).await)
                .as_str()
                .unwrap()
                .to_owned();
        set_master(&app, &admin, other).await;
        let second_url =
            ok(&upload(&app, &admin, &format!("乙{round}.png"), &content(4, round)).await)
                .as_str()
                .unwrap()
                .to_owned();
        let first = alive_files(db, config, &format!("{date}/甲{round}.png")).await;
        let second = alive_files(db, other, &format!("{date}/乙{round}.png")).await;
        let (a, b) = tokio::join!(
            delete_file(&app, &admin, first[0].0),
            delete_file(&app, &admin, second[0].0),
        );
        ok(&a);
        ok(&b);
        assert_eq!(download(&app, &first_url).await, None);
        assert_eq!(download(&app, &second_url).await, None);
    }

    if let Some(id) = original_master {
        set_master(&app, &admin, id).await;
    }
    cleanup(db).await;
}
