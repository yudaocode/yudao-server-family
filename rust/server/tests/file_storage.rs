//! 文件存储后端（DB、LOCAL、FTP、SFTP、S3）与元数据一致性的真实依赖集成测试。
//!
//! 除 `YUDAO_TEST_DATABASE_URL` / `YUDAO_TEST_REDIS_URL` 外还需要：
//! - `YUDAO_TEST_FTP_URL=ftp://用户:密码@主机:端口/可写绝对目录`（被动模式）；
//! - `YUDAO_TEST_SFTP_URL=sftp://用户:密码@主机:端口/可写绝对目录`；
//! - `YUDAO_TEST_S3_URL=http://AK:SK@主机:端口`，含公开读桶 `it-public`、私有桶 `it-private`（路径风格）。

mod common;

use axum::body::Body;
use axum::http::{Method, Request, StatusCode, header};
use common::{SEED_ADMIN, SEED_TENANT_ID, TestApp, execute, query};
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};

const DOMAIN: &str = "http://127.0.0.1:48080";
const TAG: &str = "rust-fs";

/// 1x1 PNG。
const PNG: &[u8] = &[
    0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x06, 0x00, 0x00, 0x00, 0x1F, 0x15, 0xC4,
    0x89, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9C, 0x63, 0xF8, 0xCF, 0xC0, 0xF0,
    0x1F, 0x00, 0x05, 0x00, 0x01, 0xFF, 0x89, 0x99, 0x3D, 0x1D, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45,
    0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
];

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

    async fn get(&self, app: &TestApp, uri: &str) -> Json {
        app.get(uri, &self.headers()).await
    }

    async fn send(&self, app: &TestApp, method: Method, uri: &str, body: Json) -> Json {
        app.send(method, uri, &self.headers(), Some(&body)).await
    }

    async fn delete(&self, app: &TestApp, uri: &str) -> Json {
        app.send(Method::DELETE, uri, &self.headers(), None).await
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

fn as_id(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|value| value.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号: {value}"))
}

async fn upload(app: &TestApp, session: &Session, name: &str, content: &[u8]) -> Json {
    let boundary = "----rustfsboundary";
    let mut body = Vec::new();
    body.extend_from_slice(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"directory\"\r\n\r\nrustfs\r\n"
        )
        .as_bytes(),
    );
    body.extend_from_slice(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        )
        .as_bytes(),
    );
    body.extend_from_slice(content);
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

async fn count(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(db, sql, values).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

async fn latest_file(db: &DatabaseConnection, config_id: i64) -> i64 {
    query(
        db,
        "SELECT id FROM infra_file WHERE config_id = ? AND deleted = 0 ORDER BY id DESC LIMIT 1",
        vec![config_id.into()],
    )
    .await[0]
        .try_get::<i64>("", "id")
        .unwrap()
}

/// 下载结果：经本服务 `/get/` 代理或直接访问对象存储。
#[derive(Debug, PartialEq)]
enum Fetched {
    Bytes(String, Vec<u8>),
    NotFound,
    /// 本服务返回 JSON 错误（如 SFTP 文件不存在为 500）
    Code(i64),
    Status(u16),
}

async fn fetch(app: &TestApp, http: &reqwest::Client, url: &str) -> Fetched {
    if let Some(path) = url.strip_prefix(DOMAIN) {
        let (status, headers, bytes) = app
            .raw(Request::get(path).body(Body::empty()).unwrap())
            .await;
        if status == StatusCode::NOT_FOUND {
            return Fetched::NotFound;
        }
        assert_eq!(status, StatusCode::OK);
        let kind = headers[header::CONTENT_TYPE].to_str().unwrap().to_owned();
        if kind.starts_with("application/json") {
            let body: Json = serde_json::from_slice(&bytes).unwrap();
            return Fetched::Code(body["code"].as_i64().unwrap());
        }
        return Fetched::Bytes(kind, bytes);
    }
    let response = http.get(url).send().await.unwrap();
    match response.status().as_u16() {
        200 => {
            let kind = response
                .headers()
                .get(header::CONTENT_TYPE)
                .map(|value| value.to_str().unwrap().to_owned())
                .unwrap_or_default();
            Fetched::Bytes(kind, response.bytes().await.unwrap().to_vec())
        }
        404 => Fetched::NotFound,
        status => Fetched::Status(status),
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Kind {
    /// 经本服务 `/get/` 下载；删除后的表现
    Proxy(Gone),
    S3,
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Gone {
    NotFound,
    /// SFTP：与 Java 一样文件不存在时 500
    ServerError,
}

struct Backend {
    name: String,
    storage: i32,
    config: Json,
    kind: Kind,
}

fn env_url(name: &str) -> url::Url {
    let value = std::env::var(name).unwrap_or_else(|_| panic!("需要环境变量 {name}"));
    url::Url::parse(&value).unwrap_or_else(|error| panic!("{name} 不是 URL：{error}"))
}

fn backends(local_root: &std::path::Path) -> Vec<Backend> {
    let ftp = env_url("YUDAO_TEST_FTP_URL");
    let sftp = env_url("YUDAO_TEST_SFTP_URL");
    let s3 = env_url("YUDAO_TEST_S3_URL");
    let s3_endpoint = format!(
        "{}://{}:{}",
        s3.scheme(),
        s3.host_str().unwrap(),
        s3.port().unwrap()
    );
    let remote = |url: &url::Url| {
        json!({
            "basePath": format!("{}/{TAG}", url.path().trim_end_matches('/')),
            "domain": DOMAIN,
            "host": url.host_str().unwrap(),
            "port": url.port().unwrap(),
            "username": url.username(),
            "password": url.password().unwrap(),
        })
    };
    let mut ftp_config = remote(&ftp);
    ftp_config["mode"] = json!("Passive");
    let s3_config = |bucket: &str, public: bool| {
        json!({
            "endpoint": s3_endpoint, "bucket": bucket,
            "accessKey": s3.username(), "accessSecret": s3.password().unwrap(),
            "enablePathStyleAccess": true, "enablePublicAccess": public,
        })
    };
    vec![
        Backend {
            name: "db".into(),
            storage: 1,
            config: json!({"domain": DOMAIN}),
            kind: Kind::Proxy(Gone::NotFound),
        },
        Backend {
            name: "local".into(),
            storage: 10,
            config: json!({"basePath": local_root.join("local").to_str().unwrap(), "domain": DOMAIN}),
            kind: Kind::Proxy(Gone::NotFound),
        },
        Backend {
            name: "ftp".into(),
            storage: 11,
            config: ftp_config,
            kind: Kind::Proxy(Gone::NotFound),
        },
        Backend {
            name: "sftp".into(),
            storage: 12,
            config: remote(&sftp),
            kind: Kind::Proxy(Gone::ServerError),
        },
        Backend {
            name: "s3-public".into(),
            storage: 20,
            config: s3_config("it-public", true),
            kind: Kind::S3,
        },
        Backend {
            name: "s3-private".into(),
            storage: 20,
            config: s3_config("it-private", false),
            kind: Kind::S3,
        },
    ]
}

async fn create_config(
    app: &TestApp,
    admin: &Session,
    name: &str,
    storage: i32,
    config: &Json,
) -> i64 {
    as_id(ok(&admin
        .send(
            app,
            Method::POST,
            "/admin-api/infra/file-config/create",
            json!({"name": format!("{TAG} {name}"), "storage": storage, "config": config}),
        )
        .await))
}

async fn update_config(app: &TestApp, admin: &Session, id: i64, storage: i32, config: &Json) {
    ok(&admin
        .send(
            app,
            Method::PUT,
            "/admin-api/infra/file-config/update",
            json!({"id": id, "name": format!("{TAG} {id}"), "storage": storage, "config": config}),
        )
        .await);
}

async fn set_master(app: &TestApp, admin: &Session, id: i64) {
    ok(&admin
        .send(
            app,
            Method::PUT,
            &format!("/admin-api/infra/file-config/update-master?id={id}"),
            json!({}),
        )
        .await);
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

fn assert_gone(fetched: &Fetched, gone: Gone) {
    match gone {
        Gone::NotFound => assert_eq!(*fetched, Fetched::NotFound),
        Gone::ServerError => assert_eq!(*fetched, Fetched::Code(500)),
    }
}

/// 每个后端：测试上传 → 设为主配置 → 上传、下载 → 预签名直传（仅 S3）→ 删除后对象消失。
async fn exercise(
    app: &TestApp,
    admin: &Session,
    http: &reqwest::Client,
    backend: &Backend,
) -> i64 {
    let name = &backend.name;
    let id = create_config(app, admin, name, backend.storage, &backend.config).await;
    let tested = admin
        .get(app, &format!("/admin-api/infra/file-config/test?id={id}"))
        .await;
    let tested = ok(&tested).as_str().unwrap().to_owned();
    match backend.kind {
        Kind::Proxy(_) => assert!(
            tested.starts_with(&format!("{DOMAIN}/admin-api/infra/file/{id}/get/public/")),
            "{name}: {tested}"
        ),
        Kind::S3 => {
            let public = backend.config["enablePublicAccess"] == true;
            assert_eq!(
                tested.contains("X-Amz-Signature="),
                !public,
                "{name}: {tested}"
            );
        }
    }
    match fetch(app, http, &tested).await {
        Fetched::Bytes(kind, bytes) => {
            assert!(kind.starts_with("image/jpeg"), "{name}: {kind}");
            assert!(bytes.starts_with(&[0xFF, 0xD8]), "{name}");
        }
        other => panic!("{name}: 测试文件下载失败 {other:?}"),
    }

    set_master(app, admin, id).await;
    let uploaded = upload(app, admin, "图.png", PNG).await;
    let url = ok(&uploaded).as_str().unwrap().to_owned();
    match fetch(app, http, &url).await {
        Fetched::Bytes(kind, bytes) => {
            assert_eq!(bytes, PNG, "{name}");
            assert!(kind.starts_with("image/png"), "{name}: {kind}");
        }
        other => panic!("{name}: 上传文件下载失败 {other:?}"),
    }
    let file_id = latest_file(&app.db, id).await;

    let presigned = admin
        .get(
            app,
            "/admin-api/infra/file/presigned-url?name=%E7%9B%B4%E4%BC%A0.png&directory=rustfs",
        )
        .await;
    match backend.kind {
        Kind::Proxy(_) => {
            assert_eq!(presigned["code"], 500, "{name}: {presigned}");
            assert_eq!(presigned["msg"], "系统异常", "{name}: {presigned}");
        }
        Kind::S3 => {
            let data = ok(&presigned);
            assert_eq!(as_id(&data["configId"]), id);
            let path = data["path"].as_str().unwrap();
            assert!(
                path.starts_with("rustfs/") && path.ends_with("/直传.png"),
                "{data}"
            );
            // 前端直传：Content-Type 不参与签名，任意类型都能 PUT
            let put = http
                .put(data["uploadUrl"].as_str().unwrap())
                .header(header::CONTENT_TYPE, "image/png")
                .body(PNG.to_vec())
                .send()
                .await
                .unwrap();
            assert!(put.status().is_success(), "{name}: PUT {}", put.status());
            let direct_url = data["url"].as_str().unwrap();
            match fetch(app, http, direct_url).await {
                Fetched::Bytes(_, bytes) => assert_eq!(bytes, PNG, "{name}"),
                other => panic!("{name}: 直传文件下载失败 {other:?}"),
            }
            let created = admin
                .send(
                    app,
                    Method::POST,
                    "/admin-api/infra/file/create",
                    json!({"configId": id, "url": direct_url, "path": path, "name": "直传.png", "type": "image/png", "size": PNG.len()}),
                )
                .await;
            let created = as_id(ok(&created));
            let record = admin
                .get(app, &format!("/admin-api/infra/file/get?id={created}"))
                .await;
            assert!(
                !ok(&record)["url"].as_str().unwrap().contains('?'),
                "{record}"
            );
            ok(&admin
                .delete(app, &format!("/admin-api/infra/file/delete?id={created}"))
                .await);
            assert_eq!(
                fetch(app, http, direct_url).await,
                Fetched::NotFound,
                "{name}"
            );
            if backend.config["enablePublicAccess"] == false {
                // 私有桶不签名直接访问被拒绝
                let plain = format!(
                    "{}/{}",
                    backend.config["endpoint"].as_str().unwrap(),
                    "it-private/x"
                );
                assert_eq!(
                    fetch(app, http, &plain).await,
                    Fetched::Status(403),
                    "{name}"
                );
            }
        }
    }

    ok(&admin
        .delete(app, &format!("/admin-api/infra/file/delete?id={file_id}"))
        .await);
    let fetched = fetch(app, http, &url).await;
    match backend.kind {
        Kind::Proxy(gone) => assert_gone(&fetched, gone),
        Kind::S3 => assert_eq!(fetched, Fetched::NotFound, "{name}"),
    }
    if backend.storage == 1 {
        assert_eq!(
            count(
                &app.db,
                "SELECT COUNT(*) FROM infra_file_content WHERE config_id = ? AND deleted = 0 AND path LIKE 'rustfs/%'",
                vec![id.into()],
            )
            .await,
            0
        );
    }
    id
}

#[tokio::test]
#[ignore = "需要专用 MySQL、Redis 与 FTP/SFTP/S3 服务，见文件头"]
async fn storage_backends_and_metadata_consistency() {
    let app = TestApp::new().await;
    let db = &app.db;
    let admin = login(&app).await;
    let http = reqwest::Client::new();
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
    let local_root = std::env::temp_dir().join(format!("yudao-rs-fs-{}", std::process::id()));
    std::fs::create_dir_all(&local_root).unwrap();
    let local_root = local_root.canonicalize().unwrap();

    let mut ids = Vec::new();
    for backend in backends(&local_root) {
        ids.push((
            backend.name.clone(),
            exercise(&app, &admin, &http, &backend).await,
        ));
    }
    let config_of = |name: &str| ids.iter().find(|(n, _)| n == name).unwrap().1;
    let date = yudao_framework::common::util::time::now()
        .format("%Y%m%d")
        .to_string();

    // 1. DB 存储：元数据写入失败（url 超过 1024）时内容行保留，没有对应的记录
    let long_domain = format!("{DOMAIN}/{}", "x".repeat(1100));
    let db_long = create_config(&app, &admin, "db-long", 1, &json!({"domain": long_domain})).await;
    set_master(&app, &admin, db_long).await;
    let failed = upload(&app, &admin, "回滚.png", PNG).await;
    assert_eq!(failed["code"], 500, "{failed}");
    for (table, expected) in [("infra_file_content", 1), ("infra_file", 0)] {
        assert_eq!(
            count(
                db,
                &format!("SELECT COUNT(*) FROM {table} WHERE config_id = ?"),
                vec![db_long.into()]
            )
            .await,
            expected,
            "{table}"
        );
    }

    // 2. LOCAL：登记失败时保留已写入的文件，覆盖有无共享记录两种情况
    let comp_base = local_root.join("comp");
    let comp_config = json!({"basePath": comp_base.to_str().unwrap(), "domain": DOMAIN});
    let comp = create_config(&app, &admin, "local-comp", 10, &comp_config).await;
    set_master(&app, &admin, comp).await;
    let shared_url = ok(&upload(&app, &admin, "共享.png", PNG).await)
        .as_str()
        .unwrap()
        .to_owned();
    let first = latest_file(db, comp).await;
    let long_config = json!({"basePath": comp_base.to_str().unwrap(), "domain": long_domain});
    update_config(&app, &admin, comp, 10, &long_config).await;
    let failed = upload(&app, &admin, "补偿.png", PNG).await;
    assert_eq!(failed["code"], 500, "{failed}");
    assert_eq!(
        std::fs::read(comp_base.join(format!("rustfs/{date}/补偿.png"))).unwrap(),
        PNG
    );
    let failed = upload(&app, &admin, "共享.png", b"\x89PNG\r\n\x1a\nother").await;
    assert_eq!(failed["code"], 500, "{failed}");
    assert!(comp_base.join(format!("rustfs/{date}/共享.png")).exists());
    update_config(&app, &admin, comp, 10, &comp_config).await;

    // 3. 共享对象：两条记录指向同一路径，删第一条就删掉对象，另一条记录仍在、可照常删除
    ok(&upload(&app, &admin, "共享.png", PNG).await);
    let second = latest_file(db, comp).await;
    assert_ne!(first, second);
    ok(&admin
        .delete(&app, &format!("/admin-api/infra/file/delete?id={first}"))
        .await);
    assert_eq!(fetch(&app, &http, &shared_url).await, Fetched::NotFound);
    ok(&admin
        .get(&app, &format!("/admin-api/infra/file/get?id={second}"))
        .await);
    ok(&admin
        .delete(
            &app,
            &format!("/admin-api/infra/file/delete-list?ids={second}"),
        )
        .await);
    let missing = admin
        .get(&app, &format!("/admin-api/infra/file/get?id={second}"))
        .await;
    assert_eq!(missing["code"], 1_001_003_001, "{missing}");

    // 4. LOCAL 符号链接不能逃出基础目录（系统异常）
    #[cfg(unix)]
    {
        let outside = local_root.join("outside");
        std::fs::create_dir_all(&outside).unwrap();
        std::fs::write(outside.join("secret.png"), PNG).unwrap();
        std::os::unix::fs::symlink(&outside, comp_base.join("escape")).unwrap();
        let (status, _, bytes) = app
            .raw(
                Request::get(format!(
                    "/admin-api/infra/file/{comp}/get/escape/secret.png"
                ))
                .body(Body::empty())
                .unwrap(),
            )
            .await;
        assert_eq!(status, StatusCode::OK);
        let body: Json = serde_json::from_slice(&bytes).unwrap();
        // 家族一致：符号链接越界按系统异常（500），不是路径不合法
        assert_eq!(body["code"], 500, "{body}");
    }

    // 5. 外置存储删除失败时不删记录：FTP 不可达时删除报错且记录仍在，恢复后重试成功
    let ftp = config_of("ftp");
    let ftp_backend = backends(&local_root)
        .into_iter()
        .find(|b| b.name == "ftp")
        .unwrap();
    set_master(&app, &admin, ftp).await;
    let ftp_url = ok(&upload(&app, &admin, "重试.png", PNG).await)
        .as_str()
        .unwrap()
        .to_owned();
    let ftp_file = latest_file(db, ftp).await;
    let mut broken = ftp_backend.config.clone();
    broken["port"] = json!(1);
    update_config(&app, &admin, ftp, 11, &broken).await;
    let failed = admin
        .delete(&app, &format!("/admin-api/infra/file/delete?id={ftp_file}"))
        .await;
    assert_eq!(failed["code"], 500, "{failed}");
    ok(&admin
        .get(&app, &format!("/admin-api/infra/file/get?id={ftp_file}"))
        .await);
    update_config(&app, &admin, ftp, 11, &ftp_backend.config).await;
    assert!(matches!(
        fetch(&app, &http, &ftp_url).await,
        Fetched::Bytes(..)
    ));
    ok(&admin
        .delete(&app, &format!("/admin-api/infra/file/delete?id={ftp_file}"))
        .await);
    assert_eq!(fetch(&app, &http, &ftp_url).await, Fetched::NotFound);
    let missing = admin
        .delete(&app, &format!("/admin-api/infra/file/delete?id={ftp_file}"))
        .await;
    assert_eq!(missing["code"], 1_001_003_001, "{missing}");

    // 恢复原主配置并清理
    match original_master {
        Some(original) => set_master(&app, &admin, original).await,
        None => {
            execute(
                db,
                &format!("UPDATE infra_file_config SET master = FALSE WHERE name LIKE '{TAG}%'"),
                vec![],
            )
            .await;
        }
    }
    cleanup(db).await;
    std::fs::remove_dir_all(&local_root).unwrap();
}
