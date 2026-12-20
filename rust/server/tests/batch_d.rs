//! 批次 D：地区（IP 归属地）与数据源配置的真实 MySQL + Redis 集成测试。
//!
//! 数据源配置的连接校验真实连接测试库（`YUDAO_TEST_DATABASE_URL`），密码错误、非 MySQL 地址真实失败。

mod common;

use axum::http::Method;
use common::{DATABASE_URL_ENV, Fixture, TestApp, execute, query};
use serde_json::{Value as Json, json};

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

    async fn send(&self, app: &TestApp, method: Method, uri: &str, body: Option<Json>) -> Json {
        app.send(method, uri, &self.headers(), body.as_ref()).await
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
    let access = body["data"]["accessToken"].as_str().unwrap();
    Session {
        auth: format!("Bearer {access}"),
        tenant,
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

fn error(body: &Json) -> (i64, String) {
    (
        body["code"].as_i64().unwrap(),
        body["msg"].as_str().unwrap_or_default().to_owned(),
    )
}

/// 测试库连接串 `{mysql|postgres}://user:pass@host:port/db?...` 拆成 JDBC 地址（`jdbc:{类型}://host:port/db`，
/// 不含参数）、用户名、密码。
fn test_database() -> (String, String, String) {
    let url = std::env::var(DATABASE_URL_ENV).unwrap();
    let (scheme, rest) = url.split_once("://").unwrap();
    let scheme = match scheme {
        "mysql" => "mysql",
        "postgres" | "postgresql" => "postgresql",
        other => panic!("测试库须为 MySQL 或 PostgreSQL：{other}"),
    };
    let (credentials, address) = rest.rsplit_once('@').unwrap();
    let (user, password) = credentials.split_once(':').unwrap();
    let address = address
        .split_once('?')
        .map_or(address, |(address, _)| address);
    (
        format!("jdbc:{scheme}://{address}"),
        percent_encoding::percent_decode_str(user)
            .decode_utf8_lossy()
            .into_owned(),
        percent_encoding::percent_decode_str(password)
            .decode_utf8_lossy()
            .into_owned(),
    )
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn area_tree_and_ip() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("d-area");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    // 地区接口只要求登录，没有角色的用户也能访问
    fixture
        .user(&app.db, tenant, "rustdarea", "pass1234", 0)
        .await;
    let user = login(&app, tenant, "rustdarea", "pass1234").await;

    let tree = user.get(&app, "/admin-api/system/area/tree").await;
    let provinces = ok(&tree).as_array().unwrap();
    assert_eq!(provinces.len(), 34);
    let shanghai = provinces.iter().find(|p| p["id"] == 310000).unwrap();
    assert_eq!(shanghai["name"], "上海市");
    let city = &shanghai["children"][0];
    assert_eq!(city["id"], 310100);
    let pudong = city["children"]
        .as_array()
        .unwrap()
        .iter()
        .find(|d| d["id"] == 310115)
        .unwrap();
    assert_eq!(pudong["name"], "浦东新区");
    assert_eq!(pudong["children"], json!([]));

    for (ip, expected) in [
        ("114.114.114.114", "江苏省 南京市"),
        ("202.96.209.5", "上海市 上海市"),
        ("8.8.8.8", "美国"),
        ("127.0.0.1", "全球"),
    ] {
        let body = user
            .get(&app, &format!("/admin-api/system/area/get-by-ip?ip={ip}"))
            .await;
        assert_eq!(ok(&body), expected, "{ip}");
    }
    let body = user
        .get(&app, "/admin-api/system/area/get-by-ip?ip=not-an-ip")
        .await;
    assert_eq!(body["code"], 500, "{body}");
    let body = user.get(&app, "/admin-api/system/area/get-by-ip").await;
    assert_eq!(body["code"], 400, "{body}");

    // 未登录
    let body = app
        .get("/admin-api/system/area/tree", &[("tenant-id", "1")])
        .await;
    assert_eq!(body["code"], 401, "{body}");
    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn data_source_config_crud_with_real_connection() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("d-ds");
    fixture.cleanup(&app.db).await;
    execute(
        &app.db,
        "DELETE FROM infra_data_source_config WHERE name LIKE 'rust-it-%'",
        vec![],
    )
    .await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let user_id = fixture
        .user(&app.db, tenant, "rustdds", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user_id, role).await;
    let admin = login(&app, tenant, "rustdds", "pass1234").await;
    fixture
        .user(&app.db, tenant, "rustddsplain", "pass1234", 0)
        .await;
    let plain = login(&app, tenant, "rustddsplain", "pass1234").await;

    let (address, username, password) = test_database();
    // 驱动不识别的 JDBC 参数丢弃；PostgreSQL 的 sslmode、currentSchema 换成驱动参数
    let jdbc = if address.starts_with("jdbc:postgresql:") {
        format!("{address}?sslmode=disable&currentSchema=public&ApplicationName=rust-it")
    } else {
        format!("{address}?useSSL=false&serverTimezone=Asia/Shanghai")
    };

    // 权限
    let body = plain
        .get(&app, "/admin-api/infra/data-source-config/list")
        .await;
    assert_eq!(body["code"], 403, "{body}");

    // 主库
    let body = admin
        .get(&app, "/admin-api/infra/data-source-config/get?id=0")
        .await;
    let master = ok(&body);
    assert_eq!(as_id(&master["id"]), 0);
    assert_eq!(master["name"], "master");
    assert!(
        master["url"].as_str().unwrap().starts_with(&address),
        "{master}"
    );
    assert_eq!(master["username"], username.as_str());
    assert!(master.get("password").is_none());
    assert!(master["createTime"].is_null());

    // 参数校验
    let create = "/admin-api/infra/data-source-config/create";
    let body = admin
        .send(
            &app,
            Method::POST,
            create,
            Some(json!({"url": jdbc, "username": username, "password": password})),
        )
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:数据源名称不能为空".into())
    );
    // 连接失败：密码错误、没有编入驱动的数据库、不可达
    for (url, pass) in [
        (jdbc.as_str(), "wrong-password"),
        ("jdbc:oracle:thin:@127.0.0.1:1521/yudao", password.as_str()),
        ("jdbc:mysql://127.0.0.1:1/yudao", password.as_str()),
        ("jdbc:postgresql://127.0.0.1:1/yudao", password.as_str()),
    ] {
        let body = admin
            .send(&app, Method::POST, create, Some(json!({"name": "rust-it-bad", "url": url, "username": username, "password": pass})))
            .await;
        assert_eq!(
            error(&body),
            (1_001_007_001, "数据源配置不正确，无法进行连接".into()),
            "{url}"
        );
    }
    assert!(
        query(
            &app.db,
            "SELECT id FROM infra_data_source_config WHERE name = 'rust-it-bad'",
            vec![]
        )
        .await
        .is_empty()
    );

    // 创建：真实连接测试库，密码 AES 加密存储
    let body = admin
        .send(&app, Method::POST, create, Some(json!({"name": "rust-it-ds", "url": jdbc, "username": username, "password": password})))
        .await;
    let id = as_id(ok(&body));
    let row = &query(
        &app.db,
        "SELECT password, creator, deleted FROM infra_data_source_config WHERE id = ?",
        vec![id.into()],
    )
    .await[0];
    let stored: String = row.try_get("", "password").unwrap();
    assert_ne!(stored, password);
    assert_eq!(
        yudao_framework::db::encrypt::decrypt(
            &stored,
            yudao_framework::db::encrypt::DEFAULT_ENCRYPTOR_PASSWORD
        )
        .unwrap()
        .as_deref(),
        Some(password.as_str())
    );
    assert_eq!(
        row.try_get::<Option<String>>("", "creator").unwrap(),
        Some(user_id.to_string())
    );

    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/data-source-config/get?id={id}"),
        )
        .await;
    let config = ok(&body);
    assert_eq!(config["name"], "rust-it-ds");
    assert_eq!(config["url"], jdbc.as_str());
    assert!(config.get("password").is_none());
    assert!(config["createTime"].is_i64(), "{config}");

    let body = admin
        .get(&app, "/admin-api/infra/data-source-config/list")
        .await;
    let list = ok(&body).as_array().unwrap();
    assert_eq!(as_id(&list[0]["id"]), 0);
    assert!(list.iter().any(|c| as_id(&c["id"]) == id));

    // 更新
    let update = "/admin-api/infra/data-source-config/update";
    let body = admin
        .send(&app, Method::PUT, update, Some(json!({"name": "rust-it-ds", "url": jdbc, "username": username, "password": password})))
        .await;
    assert_eq!(error(&body), (1_001_007_000, "数据源配置不存在".into()));
    let body = admin
        .send(&app, Method::PUT, update, Some(json!({"id": 99_999_999, "name": "rust-it-ds", "url": jdbc, "username": username, "password": password})))
        .await;
    assert_eq!(error(&body), (1_001_007_000, "数据源配置不存在".into()));
    let body = admin
        .send(&app, Method::PUT, update, Some(json!({"id": id, "name": "rust-it-ds2", "url": jdbc, "username": username, "password": "wrong-password"})))
        .await;
    assert_eq!(error(&body).0, 1_001_007_001);
    let body = admin
        .send(&app, Method::PUT, update, Some(json!({"id": id, "name": "rust-it-ds2", "url": jdbc, "username": username, "password": password})))
        .await;
    assert_eq!(ok(&body), true);
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/data-source-config/get?id={id}"),
        )
        .await;
    assert_eq!(ok(&body)["name"], "rust-it-ds2");

    // 删除
    let body = admin
        .send(
            &app,
            Method::DELETE,
            "/admin-api/infra/data-source-config/delete?id=99999999",
            None,
        )
        .await;
    assert_eq!(error(&body).0, 1_001_007_000);
    let body = admin
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/infra/data-source-config/delete?id={id}"),
            None,
        )
        .await;
    assert_eq!(ok(&body), true);
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/data-source-config/get?id={id}"),
        )
        .await;
    assert!(ok(&body).is_null());

    // 批量删除
    let mut ids = Vec::new();
    for name in ["rust-it-ds-a", "rust-it-ds-b"] {
        let body = admin
            .send(
                &app,
                Method::POST,
                create,
                Some(
                    json!({"name": name, "url": jdbc, "username": username, "password": password}),
                ),
            )
            .await;
        ids.push(as_id(ok(&body)));
    }
    let body = admin
        .send(
            &app,
            Method::DELETE,
            &format!(
                "/admin-api/infra/data-source-config/delete-list?ids={},{}",
                ids[0], ids[1]
            ),
            None,
        )
        .await;
    assert_eq!(ok(&body), true);
    let body = admin
        .get(&app, "/admin-api/infra/data-source-config/list")
        .await;
    assert!(!ok(&body).as_array().unwrap().iter().any(|c| {
        c["name"]
            .as_str()
            .unwrap_or_default()
            .starts_with("rust-it-")
    }));

    execute(
        &app.db,
        "DELETE FROM infra_data_source_config WHERE name LIKE 'rust-it-%'",
        vec![],
    )
    .await;
    fixture.cleanup(&app.db).await;
}
