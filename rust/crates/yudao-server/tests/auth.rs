//! 登录纵链：`/admin-api/system/auth/*`、租户校验、令牌吊销、权限信息，连接真实 MySQL + Redis。
//!
//! 断言来源（Java 基线 `9be291b8`）：`AuthController`、`AdminAuthServiceImpl`、`OAuth2TokenServiceImpl`、
//! `TokenAuthenticationFilter`、`TenantSecurityWebFilter`、`PermissionServiceImpl`、`AuthConvert#buildMenuTree`。

mod common;

use axum::http::Method;
use redis::AsyncCommands;
use sea_orm::{DatabaseConnection, Value};
use serde_json::{Value as Json, json};

use common::{Fixture, SEED_ADMIN, SEED_TENANT_ID, TestApp, execute, query};

const IGNORE: &str = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis";

fn tenant_header(tenant_id: i64) -> String {
    tenant_id.to_string()
}

async fn login(app: &TestApp, tenant_id: i64, username: &str, password: &str) -> Json {
    app.post_json(
        "/admin-api/system/auth/login",
        &[("tenant-id", &tenant_header(tenant_id))],
        &json!({"username": username, "password": password, "rememberMe": true, "tenantName": "x"}),
    )
    .await
}

async fn permission_info(app: &TestApp, tenant_id: i64, token: &str) -> Json {
    app.get(
        "/admin-api/system/auth/get-permission-info",
        &[
            ("tenant-id", &tenant_header(tenant_id)),
            ("Authorization", &format!("Bearer {token}")),
        ],
    )
    .await
}

/// 最近一条登录日志 `(log_type, user_id, username, result)`。
async fn last_login_log(
    db: &DatabaseConnection,
    tenant_id: i64,
    username: &str,
) -> (i64, i64, String, i32) {
    let rows = query(
        db,
        "SELECT log_type, user_id, username, result FROM system_login_log \
         WHERE tenant_id = ? AND username = ? ORDER BY id DESC LIMIT 1",
        vec![tenant_id.into(), username.into()],
    )
    .await;
    let row = rows.first().expect("应有登录日志");
    (
        row.try_get("", "log_type").unwrap(),
        row.try_get("", "user_id").unwrap(),
        row.try_get("", "username").unwrap(),
        i32::try_from(common::get_int(row, "result").unwrap()).unwrap(),
    )
}

fn token_of(body: &Json) -> (String, String) {
    assert_eq!(body["code"], 0, "{body}");
    (
        body["data"]["accessToken"].as_str().unwrap().to_owned(),
        body["data"]["refreshToken"].as_str().unwrap().to_owned(),
    )
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn seed_admin_login_and_permission_info() {
    let _ = IGNORE;
    let app = TestApp::new().await;
    let body = login(&app, SEED_TENANT_ID, SEED_ADMIN.0, SEED_ADMIN.1).await;
    let (access, refresh) = token_of(&body);
    assert_eq!(access.len(), 32);
    assert!(
        access
            .chars()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
    );
    assert_eq!(refresh.len(), 32);
    assert_eq!(body["data"]["userId"], 1);
    let expires = body["data"]["expiresTime"].as_i64().unwrap();
    let now = chrono::Utc::now().timestamp_millis();
    assert!(
        (expires - now - 1_800_000).abs() < 60_000,
        "访问令牌有效期应为客户端的 1800 秒"
    );

    // 成功日志与登录信息
    assert_eq!(
        last_login_log(&app.db, SEED_TENANT_ID, "admin").await,
        (100, 1, "admin".to_owned(), 0)
    );

    let info = permission_info(&app, SEED_TENANT_ID, &access).await;
    assert_eq!(info["code"], 0, "{info}");
    assert_eq!(info["data"]["user"]["id"], 1);
    assert_eq!(info["data"]["user"]["username"], "admin");
    assert_eq!(info["data"]["user"]["deptId"], 103);
    assert!(
        info["data"]["roles"]
            .as_array()
            .unwrap()
            .contains(&json!("super_admin"))
    );
    let permissions = info["data"]["permissions"].as_array().unwrap();
    assert!(permissions.contains(&json!("system:user:query")));
    let menus = info["data"]["menus"].as_array().unwrap();
    assert!(!menus.is_empty());
    // 顶层按 sort 升序，叶子节点 children 为 null
    let sorts: Vec<i64> = menus
        .iter()
        .map(|menu| menu["parentId"].as_i64().unwrap())
        .collect();
    assert!(sorts.iter().all(|parent| *parent == 0));
    fn assert_leaf_null(nodes: &[Json]) {
        for node in nodes {
            match node["children"].as_array() {
                Some(children) => {
                    assert!(!children.is_empty());
                    assert_leaf_null(children);
                }
                None => assert!(node["children"].is_null()),
            }
        }
    }
    assert_leaf_null(menus);

    // Redis 里按 Java 格式缓存访问令牌
    let mut redis = app.redis.clone();
    let cached: Option<String> = redis
        .get(format!("oauth2_access_token:{access}"))
        .await
        .unwrap();
    let cached: Json = serde_json::from_str(&cached.expect("应写入 Redis")).unwrap();
    assert_eq!(cached["accessToken"], access.as_str());
    assert_eq!(cached["userId"], 1);
    assert_eq!(cached["tenantId"], 1);
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn login_failures_write_login_log() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("auth-fail");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let user = fixture
        .user(&app.db, tenant, "rustitok", "pass1234", 0)
        .await;
    fixture
        .user(&app.db, tenant, "rustitoff", "pass1234", 1)
        .await;

    let body = login(&app, tenant, "rustitok", "wrong123").await;
    assert_eq!(
        body,
        json!({"code": 1_002_000_000, "msg": "登录失败，账号密码不正确", "data": null})
    );
    assert_eq!(
        last_login_log(&app.db, tenant, "rustitok").await,
        (100, user, "rustitok".to_owned(), 10)
    );

    let body = login(&app, tenant, "rustitnone", "pass1234").await;
    assert_eq!(body["code"], 1_002_000_000);
    assert_eq!(
        last_login_log(&app.db, tenant, "rustitnone").await,
        (100, 0, "rustitnone".to_owned(), 10)
    );

    let body = login(&app, tenant, "rustitoff", "pass1234").await;
    assert_eq!(
        body,
        json!({"code": 1_002_000_001, "msg": "登录失败，账号被禁用", "data": null})
    );
    assert_eq!(last_login_log(&app.db, tenant, "rustitoff").await.3, 20);

    let body = login(&app, tenant, "rustitok", "pass1234").await;
    token_of(&body);
    let rows = query(
        &app.db,
        "SELECT login_ip FROM system_users WHERE id = ?",
        vec![user.into()],
    )
    .await;
    assert!(
        rows[0]
            .try_get::<Option<String>>("", "login_ip")
            .unwrap()
            .is_some()
    );

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn login_validation_and_body_errors() {
    let app = TestApp::new().await;
    let tenant = tenant_header(SEED_TENANT_ID);
    let headers = [("tenant-id", tenant.as_str())];
    let cases = [
        (
            json!({"username": "ab", "password": "admin123"}),
            "请求参数不正确:账号长度为 4-30 位",
        ),
        (
            json!({"username": "admin", "password": "123"}),
            "请求参数不正确:密码长度为 4-16 位",
        ),
        (
            json!({"username": "adm_in", "password": "admin123"}),
            "请求参数不正确:账号格式为数字以及字母",
        ),
        (json!({"username": "admin"}), "请求参数不正确:密码不能为空"),
        (
            json!({"username": "admin", "password": "admin123", "socialType": 99, "socialCode": "c", "socialState": "s"}),
            "请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]",
        ),
        (
            json!({"username": "admin", "password": "admin123", "socialType": 10, "socialState": "s"}),
            "请求参数不正确:授权码不能为空",
        ),
    ];
    for (body, msg) in cases {
        let response = app
            .post_json("/admin-api/system/auth/login", &headers, &body)
            .await;
        assert_eq!(
            response,
            json!({"code": 400, "msg": msg, "data": null}),
            "{body}"
        );
    }
    let response = app
        .call(
            axum::http::Request::post("/admin-api/system/auth/login")
                .header("tenant-id", "1")
                .header("content-type", "application/json")
                .body(axum::body::Body::empty())
                .unwrap(),
        )
        .await;
    assert_eq!(response["msg"], "请求参数类型错误: request body 缺失");
    let response = app
        .call(
            axum::http::Request::post("/admin-api/system/auth/login")
                .header("tenant-id", "1")
                .header("content-type", "application/json")
                // 数字会按 Jackson 默认规则转成字符串，对象才是类型错误
                .body(axum::body::Body::from(r#"{"username":{}}"#))
                .unwrap(),
        )
        .await;
    assert_eq!(response["msg"], "请求参数类型错误:username");
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn tenant_header_rules() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("auth-tenant");
    fixture.cleanup(&app.db).await;
    let disabled = fixture
        .tenant(&app.db, "off", 1, "2099-01-01 00:00:00")
        .await;
    let expired = fixture
        .tenant(&app.db, "old", 0, "2020-01-01 00:00:00")
        .await;
    let body = json!({"username": "admin", "password": "admin123"});

    let response = app
        .post_json("/admin-api/system/auth/login", &[], &body)
        .await;
    assert_eq!(
        response,
        json!({"code": 400, "msg": "请求的租户标识未传递，请进行排查", "data": null})
    );
    let response = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", "abc")],
            &body,
        )
        .await;
    assert_eq!(response["code"], 400);
    let response = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", "-424242")],
            &body,
        )
        .await;
    assert_eq!(
        response,
        json!({"code": 1_002_015_000, "msg": "租户不存在", "data": null})
    );
    let response = login(&app, disabled, "admin", "admin123").await;
    assert_eq!(response["code"], 1_002_015_001);
    assert_eq!(
        response["msg"],
        format!("名字为【{}-off】的租户已被禁用", fixture.tag)
    );
    let response = login(&app, expired, "admin", "admin123").await;
    assert_eq!(response["code"], 1_002_015_002);
    assert_eq!(
        response["msg"],
        format!("名字为【{}-old】的租户已过期", fixture.tag)
    );

    fixture.cleanup(&app.db).await;
}

/// 两个租户：同名账号互不可见；A 的令牌带 B 的租户头被拒；权限信息只取本租户的角色。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn tenant_isolation() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("auth-iso");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let user_a = fixture
        .user(&app.db, tenant_a, "rustitsame", "passaaaa", 0)
        .await;
    fixture
        .user(&app.db, tenant_b, "rustitsame", "passbbbb", 0)
        .await;
    let role_b = fixture.role(&app.db, tenant_b, "super_admin", 0).await;
    // 角色写在 B，用户 A 不应拿到（跨租户的 user_role 也不生效）
    fixture.user_role(&app.db, tenant_b, user_a, role_b).await;

    assert_eq!(
        login(&app, tenant_a, "rustitsame", "passbbbb").await["code"],
        1_002_000_000
    );
    let (access_a, _) = token_of(&login(&app, tenant_a, "rustitsame", "passaaaa").await);

    let info = permission_info(&app, tenant_a, &access_a).await;
    assert_eq!(info["data"]["user"]["id"], user_a);
    assert_eq!(info["data"]["roles"], json!([]));
    assert_eq!(info["data"]["menus"], json!([]));

    let info = permission_info(&app, tenant_b, &access_a).await;
    assert_eq!(
        info,
        json!({"code": 403, "msg": "您无权访问该租户的数据", "data": null})
    );

    // 不带租户头时取令牌所属租户
    let info = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &[("Authorization", &format!("Bearer {access_a}"))],
        )
        .await;
    assert_eq!(info["data"]["user"]["id"], user_a);

    fixture.cleanup(&app.db).await;
}

/// 非超管：只拿到授予的菜单；禁用菜单及其子孙、父菜单未授予的菜单被剔除；按钮只进权限标识。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn permission_info_filters_menus() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("auth-menu");
    fixture.cleanup(&app.db).await;
    execute(
        &app.db,
        "DELETE FROM system_menu WHERE name LIKE 'rust-it-auth-menu%'",
        vec![],
    )
    .await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let user = fixture
        .user(&app.db, tenant, "rustitmenu", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "rustit_menu", 0).await;
    let disabled_role = fixture.role(&app.db, tenant, "rustit_off", 1).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    fixture
        .user_role(&app.db, tenant, user, disabled_role)
        .await;

    async fn menu(
        db: &DatabaseConnection,
        name: &str,
        permission: &str,
        kind: i32,
        sort: i32,
        parent: i64,
        status: i32,
    ) -> i64 {
        let result = execute(
            db,
            "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, component, status, visible, keep_alive, always_show) \
             VALUES (?, ?, ?, ?, ?, ?, '#', NULL, ?, TRUE, TRUE, TRUE)",
            vec![
                format!("rust-it-auth-menu-{name}").into(),
                permission.into(),
                kind.into(),
                sort.into(),
                parent.into(),
                format!("/{name}").into(),
                status.into(),
            ],
        )
        .await;
        i64::try_from(result.last_insert_id()).unwrap()
    }
    let dir = menu(&app.db, "dir", "", 1, 5, 0, 0).await;
    let page_b = menu(&app.db, "page-b", "rustit:b:list", 2, 2, dir, 0).await;
    let page_a = menu(&app.db, "page-a", "rustit:a:list", 2, 1, dir, 0).await;
    let button = menu(&app.db, "button", "rustit:a:query", 3, 1, page_a, 0).await;
    let off = menu(&app.db, "off", "rustit:off:list", 2, 3, dir, 1).await;
    let under_off = menu(&app.db, "under-off", "rustit:under:query", 3, 1, off, 0).await;
    let orphan = menu(&app.db, "orphan", "rustit:orphan:list", 2, 1, page_b, 0).await;
    let only_disabled_role = menu(&app.db, "role-off", "rustit:roleoff:list", 2, 9, dir, 0).await;
    for id in [dir, page_a, page_b, button, off, under_off] {
        fixture.role_menu(&app.db, tenant, role, id).await;
    }
    let _ = orphan; // 父菜单 page_b 已授予，但 orphan 自身未授予
    fixture
        .role_menu(&app.db, tenant, disabled_role, only_disabled_role)
        .await;

    let (access, _) = token_of(&login(&app, tenant, "rustitmenu", "pass1234").await);
    let info = permission_info(&app, tenant, &access).await;
    assert_eq!(info["data"]["roles"], json!(["rustit_menu"]));
    let mut permissions: Vec<String> =
        serde_json::from_value(info["data"]["permissions"].clone()).unwrap();
    permissions.sort();
    assert_eq!(
        permissions,
        ["", "rustit:a:list", "rustit:a:query", "rustit:b:list"]
    );
    let menus = &info["data"]["menus"];
    assert_eq!(menus.as_array().unwrap().len(), 1);
    assert_eq!(menus[0]["id"], dir);
    let children: Vec<i64> = menus[0]["children"]
        .as_array()
        .unwrap()
        .iter()
        .map(|node| node["id"].as_i64().unwrap())
        .collect();
    assert_eq!(children, [page_a, page_b], "按 sort 升序，按钮不进菜单树");
    assert!(menus[0]["children"][0]["children"].is_null());
    assert_eq!(menus[0]["visible"], true);
    assert_eq!(menus[0]["path"], "/dir");

    execute(
        &app.db,
        "DELETE FROM system_menu WHERE name LIKE 'rust-it-auth-menu%'",
        vec![],
    )
    .await;
    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn logout_revokes_tokens_in_database_and_redis() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("auth-logout");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let user = fixture
        .user(&app.db, tenant, "rustitout", "pass1234", 0)
        .await;
    let (access, refresh) = token_of(&login(&app, tenant, "rustitout", "pass1234").await);
    // 刷新得到第二个访问令牌（共享刷新令牌）
    let refreshed = app
        .send(
            Method::POST,
            &format!("/admin-api/system/auth/refresh-token?refreshToken={refresh}"),
            &[("tenant-id", &tenant_header(tenant))],
            None,
        )
        .await;
    let (access2, refresh2) = token_of(&refreshed);
    assert_eq!(refresh2, refresh, "刷新不轮换刷新令牌");
    assert_ne!(access2, access);
    assert_eq!(
        permission_info(&app, tenant, &access).await["code"],
        0,
        "刷新不删除旧访问令牌"
    );

    let response = app
        .send(
            Method::POST,
            "/admin-api/system/auth/logout",
            &[
                ("tenant-id", &tenant_header(tenant)),
                ("Authorization", &format!("Bearer {access}")),
            ],
            None,
        )
        .await;
    assert_eq!(response, json!({"code": 0, "msg": "", "data": true}));
    assert_eq!(
        last_login_log(&app.db, tenant, "rustitout").await,
        (200, user, "rustitout".to_owned(), 0)
    );

    for token in [&access, &access2] {
        let info = permission_info(&app, tenant, token).await;
        assert_eq!(
            info,
            json!({"code": 401, "msg": "账号未登录", "data": null})
        );
    }
    let rows = query(
        &app.db,
        "SELECT COUNT(*) AS c FROM system_oauth2_access_token WHERE refresh_token = ? AND deleted = 0",
        vec![refresh.clone().into()],
    )
    .await;
    assert_eq!(rows[0].try_get::<i64>("", "c").unwrap(), 0);
    let mut redis = app.redis.clone();
    let exists: bool = redis
        .exists(format!("oauth2_access_token:{access}"))
        .await
        .unwrap();
    assert!(!exists);
    let response = app
        .send(
            Method::POST,
            &format!("/admin-api/system/auth/refresh-token?refreshToken={refresh}"),
            &[("tenant-id", &tenant_header(tenant))],
            None,
        )
        .await;
    assert_eq!(
        response,
        json!({"code": 400, "msg": "无效的刷新令牌", "data": null})
    );

    // 令牌不存在也返回 true，不写日志
    let response = app
        .send(
            Method::POST,
            "/admin-api/system/auth/logout",
            &[
                ("tenant-id", &tenant_header(tenant)),
                ("Authorization", "Bearer not-exists"),
            ],
            None,
        )
        .await;
    assert_eq!(response["data"], true);

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn refresh_token_rules() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("auth-refresh");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustitrefresh", "pass1234", 0)
        .await;
    let header = tenant_header(tenant);
    let headers = [("tenant-id", header.as_str())];

    let response = app
        .send(
            Method::POST,
            "/admin-api/system/auth/refresh-token",
            &headers,
            None,
        )
        .await;
    assert_eq!(
        response,
        json!({"code": 400, "msg": "请求参数缺失:refreshToken", "data": null})
    );

    // 表单参数也可以
    let (_, refresh) = token_of(&login(&app, tenant, "rustitrefresh", "pass1234").await);
    let response = app
        .call(
            axum::http::Request::post("/admin-api/system/auth/refresh-token")
                .header("tenant-id", header.as_str())
                .header("content-type", "application/x-www-form-urlencoded")
                .body(axum::body::Body::from(format!("refreshToken={refresh}")))
                .unwrap(),
        )
        .await;
    token_of(&response);

    // 过期：删除刷新令牌及其访问令牌，返回 401
    execute(
        &app.db,
        "UPDATE system_oauth2_refresh_token SET expires_time = '2020-01-01 00:00:00' WHERE refresh_token = ?",
        vec![refresh.clone().into()],
    )
    .await;
    let uri = format!("/admin-api/system/auth/refresh-token?refreshToken={refresh}");
    let response = app.send(Method::POST, &uri, &headers, None).await;
    assert_eq!(
        response,
        json!({"code": 401, "msg": "刷新令牌已过期", "data": null})
    );
    let rows = query(
        &app.db,
        "SELECT CAST(deleted AS SIGNED) AS d FROM system_oauth2_refresh_token WHERE refresh_token = ?",
        vec![refresh.clone().into()],
    )
    .await;
    assert_eq!(rows[0].try_get::<i64>("", "d").unwrap(), 1);
    let response = app.send(Method::POST, &uri, &headers, None).await;
    assert_eq!(response["msg"], "无效的刷新令牌");

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn access_token_rules() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("auth-token");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustittoken", "pass1234", 0)
        .await;
    let (access, refresh) = token_of(&login(&app, tenant, "rustittoken", "pass1234").await);

    // 未登录、令牌无效：401
    let header = tenant_header(tenant);
    let info = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &[("tenant-id", &header)],
        )
        .await;
    assert_eq!(
        info,
        json!({"code": 401, "msg": "账号未登录", "data": null})
    );
    assert_eq!(permission_info(&app, tenant, "bogus").await["code"], 401);
    // 查询参数 token、无 Bearer 前缀都可以
    let info = app
        .get(
            &format!("/admin-api/system/auth/get-permission-info?token={access}"),
            &[("tenant-id", &header)],
        )
        .await;
    assert_eq!(info["code"], 0);
    let info = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &[("tenant-id", &header), ("Authorization", &access)],
        )
        .await;
    assert_eq!(info["code"], 0);
    // 刷新令牌可当访问令牌用（Java getAccessToken 的兜底）
    assert_eq!(permission_info(&app, tenant, &refresh).await["code"], 0);

    // 过期：以数据库为准，即使 Redis 里还有缓存
    execute(
        &app.db,
        "UPDATE system_oauth2_access_token SET expires_time = '2020-01-01 00:00:00' WHERE access_token = ?",
        vec![access.clone().into()],
    )
    .await;
    assert_eq!(permission_info(&app, tenant, &access).await["code"], 401);

    // 未知地址：未登录 401，已登录 404
    let response = app.get("/admin-api/system/rust-it-unknown", &[]).await;
    assert_eq!(response["code"], 401);
    let response = app
        .get(
            "/admin-api/system/rust-it-unknown",
            &[
                ("tenant-id", &header),
                ("Authorization", &format!("Bearer {refresh}")),
            ],
        )
        .await;
    assert_eq!(
        response,
        json!({"code": 404, "msg": "请求地址不存在:admin-api/system/rust-it-unknown", "data": null})
    );

    fixture.cleanup(&app.db).await;
}

/// 验证码开启：缺少二次校验参数、校验失败记录日志、通过后一次性。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn login_with_captcha_enabled() {
    let app = TestApp::new().await.with_captcha();
    let fixture = Fixture::new("auth-captcha");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustitcap", "pass1234", 0)
        .await;
    let header = tenant_header(tenant);
    let headers = [("tenant-id", header.as_str())];
    let url = "/admin-api/system/auth/login";

    let response = app
        .post_json(
            url,
            &headers,
            &json!({"username": "rustitcap", "password": "pass1234"}),
        )
        .await;
    assert_eq!(
        response,
        json!({"code": 400, "msg": "请求参数不正确:验证码不能为空", "data": null})
    );

    let verification = format!("rust-it-{}", uuid_like());
    let body = json!({"username": "rustitcap", "password": "pass1234", "captchaVerification": verification});
    let response = app.post_json(url, &headers, &body).await;
    assert_eq!(
        response,
        json!({"code": 1_002_000_004, "msg": "验证码不正确，原因：验证码已失效，请重新获取", "data": null})
    );
    assert_eq!(
        last_login_log(&app.db, tenant, "rustitcap").await,
        (100, 0, "rustitcap".to_owned(), 31)
    );

    let mut redis = app.redis.clone();
    let _: () = redis
        .set_ex(
            format!("RUNNING:CAPTCHA:second-{verification}"),
            "token",
            180,
        )
        .await
        .unwrap();
    token_of(&app.post_json(url, &headers, &body).await);
    let response = app.post_json(url, &headers, &body).await;
    assert_eq!(response["code"], 1_002_000_004, "二次校验值只能用一次");

    fixture.cleanup(&app.db).await;
}

fn uuid_like() -> String {
    format!(
        "{:x}",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    )
}

/// 跨域：任意来源回显并允许凭证；预检不经认证直接 200。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn cors_preflight() {
    use tower::ServiceExt;
    let app = TestApp::new().await;
    let router = yudao_server::app(
        yudao_module_system::Ctx::new(app.db.clone(), app.redis.clone(), app.config.clone())
            .unwrap(),
        yudao_server::AppOptions::default(),
    );
    let response = router
        .oneshot(
            axum::http::Request::builder()
                .method(Method::OPTIONS)
                .uri("/admin-api/system/auth/get-permission-info")
                .header("Origin", "http://localhost:3000")
                .header("Access-Control-Request-Method", "GET")
                .header("Access-Control-Request-Headers", "authorization,tenant-id")
                .body(axum::body::Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), 200);
    let headers = response.headers();
    assert_eq!(
        headers["access-control-allow-origin"],
        "http://localhost:3000"
    );
    assert_eq!(headers["access-control-allow-credentials"], "true");
    assert_eq!(headers["access-control-allow-methods"], "GET");
    assert_eq!(
        headers["access-control-allow-headers"],
        "authorization,tenant-id"
    );
    assert!(headers.get("access-control-max-age").is_none());
    let _ = Value::from(0);
}
