//! 批次 B：系统管理与基础设施的真实 MySQL + Redis 集成测试。
//!
//! 覆盖：双租户隔离、无权限 403、单字段校验文案、五种数据权限、7 个操作日志点、
//! 禁用/删除用户后令牌失效、创建租户在配额处失败时整体回滚、字典/参数配置/文件往返、API 访问日志。

mod common;

use axum::body::Body;
use axum::http::{Method, Request, StatusCode, header};
use common::{Fixture, SEED_ADMIN, SEED_TENANT_ID, TestApp, execute, query};
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};

/// 登录后的会话：租户与令牌。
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
    let token = body["data"]["accessToken"].as_str().unwrap();
    Session {
        tenant,
        auth: format!("Bearer {token}"),
    }
}

impl Session {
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

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

/// 编号：超出 JS 安全整数范围时序列化为字符串。
fn as_id(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|value| value.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号: {value}"))
}

fn id_of(body: &Json) -> i64 {
    as_id(ok(body))
}

/// 用户分页里，名称以 `prefix` 开头的账号（排序后）。
async fn page_usernames(app: &TestApp, session: &Session, prefix: &str) -> Vec<String> {
    let body = session
        .get(app, "/admin-api/system/user/page?pageNo=1&pageSize=100")
        .await;
    let mut names: Vec<String> = ok(&body)["list"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|user| user["username"].as_str())
        .filter(|name| name.starts_with(prefix))
        .map(str::to_owned)
        .collect();
    names.sort();
    names
}

async fn menu_ids(db: &DatabaseConnection, permissions: &[&str]) -> Vec<i64> {
    let placeholders = vec!["?"; permissions.len()].join(",");
    query(
        db,
        &format!("SELECT id FROM system_menu WHERE deleted = 0 AND permission IN ({placeholders})"),
        permissions.iter().map(|value| (*value).into()).collect(),
    )
    .await
    .iter()
    .map(|row| row.try_get::<i64>("", "id").unwrap())
    .collect()
}

async fn count(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(db, sql, values).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

/// 租户内的超级管理员（角色编码 `super_admin`）。
async fn super_admin(app: &TestApp, fixture: &Fixture, tenant: i64, username: &str) -> Session {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    login(app, tenant, username, "pass1234").await
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn tenant_isolation_permission_and_validation() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("sys-iso");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let admin_a = super_admin(&app, &fixture, tenant_a, "rustisoadm").await;
    let admin_b = super_admin(&app, &fixture, tenant_b, "rustisobdm").await;

    // A 建岗位与用户
    let post = id_of(
        &admin_a
            .send(
                &app,
                Method::POST,
                "/admin-api/system/post/create",
                json!({"name": "岗位A", "code": "rust_iso_post", "sort": 1, "status": 0}),
            )
            .await,
    );
    let user = id_of(
        &admin_a
            .send(
                &app,
                Method::POST,
                "/admin-api/system/user/create",
                json!({"username": "rustisoa1", "nickname": "隔离A", "password": "pass1234", "postIds": [post]}),
            )
            .await,
    );
    assert_eq!(
        page_usernames(&app, &admin_a, "rustisoa1").await,
        ["rustisoa1"]
    );

    // B 看不到、改不了 A 的数据
    assert!(page_usernames(&app, &admin_b, "rustisoa1").await.is_empty());
    let got = admin_b
        .get(&app, &format!("/admin-api/system/user/get?id={user}"))
        .await;
    assert!(ok(&got).is_null(), "{got}");
    let deleted = admin_b
        .delete(&app, &format!("/admin-api/system/user/delete?id={user}"))
        .await;
    assert_eq!(deleted["code"], 1_002_003_003, "{deleted}");
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_users WHERE id = ? AND deleted = 0",
            vec![user.into()]
        )
        .await,
        1
    );
    let posts = admin_b
        .get(&app, "/admin-api/system/post/page?pageNo=1&pageSize=100")
        .await;
    assert!(
        !ok(&posts)["list"]
            .as_array()
            .unwrap()
            .iter()
            .any(|item| item["code"] == "rust_iso_post"),
        "{posts}"
    );
    // A 的岗位关联只落在 A 租户
    assert_eq!(
        count(&app.db, "SELECT COUNT(*) FROM system_user_post WHERE user_id = ? AND post_id = ? AND tenant_id = ?", vec![user.into(), post.into(), tenant_a.into()]).await,
        1
    );

    // 没有菜单权限的角色：403
    let plain = fixture
        .user(&app.db, tenant_a, "rustisoplain", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant_a, "rust_plain", 0).await;
    fixture.user_role(&app.db, tenant_a, plain, role).await;
    let plain = login(&app, tenant_a, "rustisoplain", "pass1234").await;
    let denied = plain
        .get(&app, "/admin-api/system/user/page?pageNo=1&pageSize=10")
        .await;
    assert_eq!(denied["code"], 403, "{denied}");
    assert_eq!(denied["msg"], "没有该操作权限", "{denied}");

    // 单字段校验文案
    let invalid = admin_a
        .send(
            &app,
            Method::POST,
            "/admin-api/system/user/create",
            json!({"username": "a_b", "nickname": "x", "password": "pass1234"}),
        )
        .await;
    assert_eq!(invalid["code"], 400, "{invalid}");
    assert_eq!(
        invalid["msg"], "请求参数不正确:用户账号由 数字、字母 组成",
        "{invalid}"
    );

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn data_scope_five_values() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("sys-scope");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let dept = |name: &'static str, parent: i64| {
        let db = app.db.clone();
        async move {
            let result = execute(
                &db,
                "INSERT INTO system_dept (name, parent_id, sort, status, tenant_id) VALUES (?, ?, 0, 0, ?)",
                vec![name.into(), parent.into(), tenant.into()],
            )
            .await;
            i64::try_from(result.last_insert_id()).unwrap()
        }
    };
    let d1 = dept("范围-根", 0).await;
    let d2 = dept("范围-子", d1).await;
    let d3 = dept("范围-旁", 0).await;
    let viewer = fixture
        .user(&app.db, tenant, "rustds1", "pass1234", 0)
        .await;
    let child = fixture
        .user(&app.db, tenant, "rustds2", "pass1234", 0)
        .await;
    let other = fixture
        .user(&app.db, tenant, "rustds3", "pass1234", 0)
        .await;
    for (user, dept) in [(viewer, d1), (child, d2), (other, d3)] {
        execute(
            &app.db,
            "UPDATE system_users SET dept_id = ? WHERE id = ?",
            vec![dept.into(), user.into()],
        )
        .await;
    }
    let role = fixture.role(&app.db, tenant, "rust_scope", 0).await;
    fixture.user_role(&app.db, tenant, viewer, role).await;
    for menu in menu_ids(&app.db, &["system:user:query"]).await {
        fixture.role_menu(&app.db, tenant, role, menu).await;
    }
    let session = login(&app, tenant, "rustds1", "pass1234").await;

    let cases: [(i32, String, &[&str]); 5] = [
        (1, String::new(), &["rustds1", "rustds2", "rustds3"]),
        (2, format!("[{d3}]"), &["rustds1", "rustds3"]),
        (3, String::new(), &["rustds1"]),
        (4, String::new(), &["rustds1", "rustds2"]),
        (5, String::new(), &["rustds1"]),
    ];
    for (scope, dept_ids, expected) in cases {
        execute(
            &app.db,
            "UPDATE system_role SET data_scope = ?, data_scope_dept_ids = ? WHERE id = ?",
            vec![scope.into(), dept_ids.into(), role.into()],
        )
        .await;
        assert_eq!(
            page_usernames(&app, &session, "rustds").await,
            expected,
            "data_scope={scope}"
        );
    }
    // 部门列表同样受限：仅本部门时看到 d1
    execute(
        &app.db,
        "UPDATE system_role SET data_scope = 3 WHERE id = ?",
        vec![role.into()],
    )
    .await;
    for menu in menu_ids(&app.db, &["system:dept:query"]).await {
        fixture.role_menu(&app.db, tenant, role, menu).await;
    }
    let depts = session.get(&app, "/admin-api/system/dept/list").await;
    let ids: Vec<i64> = ok(&depts)
        .as_array()
        .unwrap()
        .iter()
        .map(|dept| as_id(&dept["id"]))
        .collect();
    assert_eq!(ids, [d1], "{depts}");

    fixture.cleanup(&app.db).await;
}

/// 本租户的操作日志 `(type, sub_type, action)`，按编号排序。
async fn operate_logs(db: &DatabaseConnection, tenant: i64) -> Vec<(String, String, String)> {
    query(
        db,
        "SELECT type, sub_type, action FROM system_operate_log WHERE tenant_id = ? ORDER BY id",
        vec![tenant.into()],
    )
    .await
    .iter()
    .map(|row| {
        (
            row.try_get::<String>("", "type").unwrap(),
            row.try_get::<String>("", "sub_type").unwrap(),
            row.try_get::<String>("", "action").unwrap(),
        )
    })
    .collect()
}

async fn token_rejected(app: &TestApp, session: &Session) -> bool {
    let body = session
        .get(app, "/admin-api/system/auth/get-permission-info")
        .await;
    body["code"] == 401
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn operate_logs_and_token_revocation() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("sys-log");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustlogadm").await;

    let user = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/system/user/create",
                json!({"username": "rustlog1", "nickname": "日志甲", "password": "pass1234"}),
            )
            .await,
    );
    let member = login(&app, tenant, "rustlog1", "pass1234").await;
    assert!(!token_rejected(&app, &member).await);
    ok(&admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/user/update",
            json!({"id": user, "username": "rustlog1", "nickname": "日志乙"}),
        )
        .await);
    ok(&admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/user/update-password",
            json!({"id": user, "password": "pass5678"}),
        )
        .await);
    // 禁用：令牌立即失效
    ok(&admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/user/update-status",
            json!({"id": user, "status": 1}),
        )
        .await);
    assert!(token_rejected(&app, &member).await, "禁用后令牌应失效");
    ok(&admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/user/update-status",
            json!({"id": user, "status": 0}),
        )
        .await);
    let member = login(&app, tenant, "rustlog1", "pass5678").await;
    ok(&admin
        .delete(&app, &format!("/admin-api/system/user/delete?id={user}"))
        .await);
    assert!(token_rejected(&app, &member).await, "删除后令牌应失效");

    let role = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/system/role/create",
                json!({"name": "日志角色", "code": "rust_log_role", "sort": 1, "status": 0}),
            )
            .await,
    );
    ok(&admin
        .send(&app, Method::PUT, "/admin-api/system/role/update", json!({"id": role, "name": "日志角色2", "code": "rust_log_role", "sort": 1, "status": 0}))
        .await);
    ok(&admin
        .delete(&app, &format!("/admin-api/system/role/delete?id={role}"))
        .await);

    let logs = operate_logs(&app.db, tenant).await;
    let kinds: Vec<(&str, &str)> = logs
        .iter()
        .map(|(kind, sub, _)| (kind.as_str(), sub.as_str()))
        .collect();
    assert_eq!(
        kinds,
        [
            ("SYSTEM 用户", "创建用户"),
            ("SYSTEM 用户", "更新用户"),
            ("SYSTEM 用户", "重置用户密码"),
            ("SYSTEM 用户", "删除用户"),
            ("SYSTEM 角色", "创建角色"),
            ("SYSTEM 角色", "更新角色"),
            ("SYSTEM 角色", "删除角色"),
        ],
        "{logs:?}"
    );
    assert_eq!(logs[0].2, "创建了用户【日志甲】");
    assert!(
        logs[1].2.starts_with("更新了用户【日志甲】: "),
        "{}",
        logs[1].2
    );
    assert!(
        logs[1].2.contains("从【日志甲】修改为【日志乙】"),
        "{}",
        logs[1].2
    );
    assert_eq!(logs[2].2, "重置了用户【日志乙】的密码");
    assert_eq!(logs[3].2, "删除了用户【日志乙】");
    assert_eq!(logs[4].2, "创建了角色【日志角色】");
    assert!(
        logs[5].2.starts_with("更新了角色【日志角色】: "),
        "{}",
        logs[5].2
    );
    assert!(
        logs[5].2.contains("从【日志角色】修改为【日志角色2】"),
        "{}",
        logs[5].2
    );
    assert_eq!(logs[6].2, "删除了角色【日志角色2】");

    // 操作日志分页接口能查到
    let page = admin
        .get(
            &app,
            "/admin-api/system/operate-log/page?pageNo=1&pageSize=20",
        )
        .await;
    assert_eq!(ok(&page)["total"], 7, "{page}");
    let latest = &ok(&page)["list"][0];
    assert!(latest["userName"].is_string(), "{latest}");
    let detail = admin
        .get(
            &app,
            &format!(
                "/admin-api/system/operate-log/get?id={}",
                as_id(&latest["id"])
            ),
        )
        .await;
    assert_eq!(ok(&detail)["id"], latest["id"]);
    assert_eq!(ok(&detail).get("userName"), Some(&Json::Null));

    fixture.cleanup(&app.db).await;
}

fn tenant_body(name: &str, account_count: i32, username: &str) -> Json {
    json!({
        "name": name,
        "contactName": "rust-it",
        "status": 0,
        "websites": [],
        "packageId": 111,
        "expireTime": 4_102_416_000_000_i64,
        "accountCount": account_count,
        "username": username,
        "password": "pass1234",
    })
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn create_tenant_is_atomic() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("sys-txn");
    fixture.cleanup(&app.db).await;
    let admin = login(&app, SEED_TENANT_ID, SEED_ADMIN.0, SEED_ADMIN.1).await;
    // 其它用例并发建删数据，这里只看「没有所属租户的角色」和本用例的账号
    const ORPHAN_ROLES: &str = "SELECT COUNT(*) FROM system_role r \
         WHERE NOT EXISTS (SELECT 1 FROM system_tenant t WHERE t.id = r.tenant_id)";
    let orphan_roles_before = count(&app.db, ORPHAN_ROLES, vec![]).await;

    // 配额 0：建管理员时失败，租户、角色、用户都不留
    let failed = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/system/tenant/create",
            tenant_body("rust-it-sys-txn-fail", 0, "rusttxnfail"),
        )
        .await;
    assert_eq!(failed["code"], 1_002_003_008, "{failed}");
    assert!(failed["msg"].as_str().unwrap().contains("(0)"), "{failed}");
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_tenant WHERE name = 'rust-it-sys-txn-fail'",
            vec![]
        )
        .await,
        0
    );
    assert_eq!(
        count(&app.db, ORPHAN_ROLES, vec![]).await,
        orphan_roles_before
    );
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_users WHERE username = 'rusttxnfail'",
            vec![]
        )
        .await,
        0
    );

    // 正常创建：新租户的管理员能登录，带租户管理员角色
    let tenant = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/system/tenant/create",
                tenant_body("rust-it-sys-txn-ok", 10, "rusttxnok"),
            )
            .await,
    );
    let tenant_admin = login(&app, tenant, "rusttxnok", "pass1234").await;
    let info = tenant_admin
        .get(&app, "/admin-api/system/auth/get-permission-info")
        .await;
    assert_eq!(ok(&info)["roles"], json!(["tenant_admin"]), "{info}");
    let detail = admin
        .get(&app, &format!("/admin-api/system/tenant/get?id={tenant}"))
        .await;
    assert_eq!(ok(&detail)["name"], "rust-it-sys-txn-ok", "{detail}");
    // 联系人回填为新管理员（TenantRespVO 不返回该字段，直接查库）
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_tenant t JOIN system_users u ON u.id = t.contact_user_id \
             WHERE t.id = ? AND u.username = 'rusttxnok'",
            vec![tenant.into()]
        )
        .await,
        1
    );

    fixture.cleanup(&app.db).await;
}

fn multipart(name: &str, content: &[u8], directory: Option<&str>) -> (String, Vec<u8>) {
    let boundary = "----rustitboundary";
    let mut body = Vec::new();
    if let Some(directory) = directory {
        body.extend_from_slice(
            format!("--{boundary}\r\nContent-Disposition: form-data; name=\"directory\"\r\n\r\n{directory}\r\n").as_bytes(),
        );
    }
    body.extend_from_slice(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        )
        .as_bytes(),
    );
    body.extend_from_slice(content);
    body.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
    (format!("multipart/form-data; boundary={boundary}"), body)
}

async fn upload(
    app: &TestApp,
    session: &Session,
    name: &str,
    content: &[u8],
    directory: Option<&str>,
) -> Json {
    let (content_type, body) = multipart(name, content, directory);
    let request = Request::post("/admin-api/infra/file/upload")
        .header("tenant-id", &session.tenant)
        .header(header::AUTHORIZATION, &session.auth)
        .header(header::CONTENT_TYPE, content_type)
        .body(Body::from(body))
        .unwrap();
    app.call(request).await
}

/// 1x1 PNG。
const PNG: &[u8] = &[
    0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x06, 0x00, 0x00, 0x00, 0x1F, 0x15, 0xC4,
    0x89, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9C, 0x63, 0xF8, 0xCF, 0xC0, 0xF0,
    0x1F, 0x00, 0x05, 0x00, 0x01, 0xFF, 0x89, 0x99, 0x3D, 0x1D, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45,
    0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
];

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn dict_config_file_and_api_log_round_trip() {
    let app = TestApp::new().await;
    let db = &app.db;
    execute(
        db,
        "DELETE FROM system_dict_data WHERE dict_type = 'rust_it_dict'",
        vec![],
    )
    .await;
    execute(
        db,
        "DELETE FROM system_dict_type WHERE type = 'rust_it_dict'",
        vec![],
    )
    .await;
    execute(
        db,
        "DELETE FROM infra_config WHERE config_key = 'rust.it.key'",
        vec![],
    )
    .await;
    let admin = login(&app, SEED_TENANT_ID, SEED_ADMIN.0, SEED_ADMIN.1).await;

    // 字典：类型 → 数据 → 有数据时不能删类型 → 先删数据再删类型
    let dict_type = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/system/dict-type/create",
                json!({"name": "rust-it 字典", "type": "rust_it_dict", "status": 0}),
            )
            .await,
    );
    let dict_data = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/system/dict-data/create",
                json!({"dictType": "rust_it_dict", "label": "甲", "value": "a", "sort": 1, "status": 0}),
            )
            .await,
    );
    let simple = admin
        .get(&app, "/admin-api/system/dict-data/simple-list")
        .await;
    assert!(
        ok(&simple)
            .as_array()
            .unwrap()
            .iter()
            .any(|item| item["dictType"] == "rust_it_dict" && item["value"] == "a")
    );
    let blocked = admin
        .delete(
            &app,
            &format!("/admin-api/system/dict-type/delete?id={dict_type}"),
        )
        .await;
    assert_ne!(blocked["code"], 0, "{blocked}");
    ok(&admin
        .delete(
            &app,
            &format!("/admin-api/system/dict-data/delete?id={dict_data}"),
        )
        .await);
    ok(&admin
        .delete(
            &app,
            &format!("/admin-api/system/dict-type/delete?id={dict_type}"),
        )
        .await);

    // 参数配置：创建 → 按键取值 → 重复键 → 删除
    let config = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/infra/config/create",
                json!({"category": "rust", "name": "rust-it", "key": "rust.it.key", "value": "v1", "visible": true}),
            )
            .await,
    );
    let value = admin
        .get(
            &app,
            "/admin-api/infra/config/get-value-by-key?key=rust.it.key",
        )
        .await;
    assert_eq!(ok(&value), "v1");
    let duplicate = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/config/create",
            json!({"category": "rust", "name": "rust-it", "key": "rust.it.key", "value": "v2", "visible": true}),
        )
        .await;
    assert_eq!(duplicate["code"], 1_001_000_002, "{duplicate}");
    ok(&admin
        .delete(&app, &format!("/admin-api/infra/config/delete?id={config}"))
        .await);

    // 文件：建 DB 存储配置并设为主配置，上传、下载、分页、删除，最后恢复原主配置
    // 之前中断的运行可能留下 rust-it 配置（甚至是主配置）：只记住非测试的主配置，再清掉残留
    let original_master: Option<i64> = query(
        db,
        "SELECT id FROM infra_file_config WHERE master = TRUE AND deleted = 0 AND name NOT LIKE 'rust-it%'",
        vec![],
    )
    .await
    .first()
    .map(|row| row.try_get::<i64>("", "id").unwrap());
    for table in ["infra_file_content", "infra_file"] {
        execute(
            db,
            &format!(
                "DELETE FROM {table} WHERE config_id IN (SELECT id FROM infra_file_config WHERE name LIKE 'rust-it%')"
            ),
            vec![],
        )
        .await;
    }
    execute(
        db,
        "DELETE FROM infra_file_config WHERE name LIKE 'rust-it%'",
        vec![],
    )
    .await;
    let file_config = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/infra/file-config/create",
                json!({"name": "rust-it 数据库", "storage": 1, "config": {"domain": "http://127.0.0.1:48080"}, "remark": "rust-it"}),
            )
            .await,
    );
    let invalid = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/file-config/create",
            json!({"name": "rust-it 坏", "storage": 1, "config": {"domain": "not a url"}}),
        )
        .await;
    assert_eq!(invalid["code"], 400, "{invalid}");
    assert_eq!(
        invalid["msg"], "请求参数不正确:domain 必须是 URL 格式",
        "{invalid}"
    );
    let got = admin
        .get(
            &app,
            &format!("/admin-api/infra/file-config/get?id={file_config}"),
        )
        .await;
    assert_eq!(
        ok(&got)["config"]["@class"],
        "cn.iocoder.yudao.module.infra.framework.file.core.client.db.DBFileClientConfig"
    );
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/file-config/update-master?id={file_config}"),
            json!({}),
        )
        .await);

    let url = upload(&app, &admin, "图.png", PNG, Some("rustit")).await;
    let url = ok(&url).as_str().unwrap().to_owned();
    let date = yudao_framework::common::util::time::now()
        .format("%Y%m%d")
        .to_string();
    assert_eq!(
        url,
        format!(
            "http://127.0.0.1:48080/admin-api/infra/file/{file_config}/get/rustit/{date}/%E5%9B%BE.png"
        )
    );
    let download = url.trim_start_matches("http://127.0.0.1:48080");
    let (status, headers, bytes) = app
        .raw(Request::get(download).body(Body::empty()).unwrap())
        .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(headers[header::CONTENT_TYPE], "image/png;charset=UTF-8");
    assert_eq!(headers["x-content-type-options"], "nosniff");
    assert!(
        headers[header::CONTENT_DISPOSITION]
            .to_str()
            .unwrap()
            .starts_with("inline;")
    );
    assert_eq!(bytes, PNG);

    let page = admin
        .get(
            &app,
            "/admin-api/infra/file/page?pageNo=1&pageSize=10&path=rustit",
        )
        .await;
    let file = ok(&page)["list"][0].clone();
    assert_eq!(file["name"], "图.png", "{page}");
    assert_eq!(file["type"], "image/png");
    assert_eq!(file["size"], PNG.len());

    // 类型白名单、目录校验
    let exe = upload(&app, &admin, "a.exe", b"MZ\x90\x00\x03\x00\x00\x00", None).await;
    assert_eq!(exe["code"], 1_001_003_004, "{exe}");
    let disguised = upload(&app, &admin, "a.jpg", PNG, None).await;
    assert_eq!(disguised["code"], 1_001_003_004, "{disguised}");
    let traversal = upload(&app, &admin, "a.png", PNG, Some("../x")).await;
    assert_eq!(
        traversal["msg"], "请求参数不正确:文件目录不正确",
        "{traversal}"
    );

    let tested = admin
        .get(
            &app,
            &format!("/admin-api/infra/file-config/test?id={file_config}"),
        )
        .await;
    assert!(
        ok(&tested)
            .as_str()
            .unwrap()
            .contains(&format!("/infra/file/{file_config}/get/public/")),
        "{tested}"
    );

    let file_id = as_id(&file["id"]);
    ok(&admin
        .delete(&app, &format!("/admin-api/infra/file/delete?id={file_id}"))
        .await);
    let (status, _, bytes) = app
        .raw(Request::get(download).body(Body::empty()).unwrap())
        .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert!(bytes.is_empty());

    // 主配置不能删；恢复原主配置后再删
    let master_delete = admin
        .delete(
            &app,
            &format!("/admin-api/infra/file-config/delete?id={file_config}"),
        )
        .await;
    assert_eq!(master_delete["code"], 1_001_006_001, "{master_delete}");
    if let Some(original) = original_master {
        ok(&admin
            .send(
                &app,
                Method::PUT,
                &format!("/admin-api/infra/file-config/update-master?id={original}"),
                json!({}),
            )
            .await);
    } else {
        execute(
            db,
            "UPDATE infra_file_config SET master = FALSE WHERE id = ?",
            vec![file_config.into()],
        )
        .await;
    }
    ok(&admin
        .delete(
            &app,
            &format!("/admin-api/infra/file-config/delete?id={file_config}"),
        )
        .await);
    execute(
        db,
        "DELETE FROM infra_file_content WHERE config_id = ?",
        vec![file_config.into()],
    )
    .await;
    execute(
        db,
        "DELETE FROM infra_file WHERE config_id = ?",
        vec![file_config.into()],
    )
    .await;
    execute(
        db,
        "DELETE FROM infra_file_config WHERE id = ?",
        vec![file_config.into()],
    )
    .await;

    // API 访问日志（异步写入）：带租户、用户和脱敏前的查询参数
    let mut found = 0;
    for _ in 0..30 {
        found = count(
            db,
            "SELECT COUNT(*) FROM infra_api_access_log WHERE tenant_id = 1 AND user_id = 1 \
             AND request_url = '/admin-api/infra/config/get-value-by-key' AND request_params LIKE '%rust.it.key%' AND result_code = 0",
            vec![],
        )
        .await;
        if found > 0 {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    assert!(found > 0, "没有写入 API 访问日志");
    execute(db, "DELETE FROM infra_api_access_log WHERE request_url LIKE '/admin-api/infra/%' AND request_params LIKE '%rust%'", vec![]).await;
}
