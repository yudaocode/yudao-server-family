//! 客户端重复、租户或套餐缺失、用户已删除时的登录、建用户与分配菜单，连接真实数据库与 Redis。
//!
//! 断言来源（Java 基线 `9be291b8`）：`OAuth2ClientMapper#selectByClientId`（重复行抛 TooManyResultsException）、
//! `TenantServiceImpl#handleTenantInfo/handleTenantMenu`（租户、套餐为 null 时空指针）、`AdminAuthServiceImpl#logout`。
//!
//! 重复的 `default` 客户端会让同库的登录全部失败，所以本文件只放一个用例，结果收齐、数据删掉后再断言。

mod common;

use axum::http::Method;
use serde_json::{Value as Json, json};

use common::{Fixture, TestApp, execute, get_int, query};

/// 不存在的租户编号。
const MISSING_TENANT: i64 = 987_654_321;

async fn count(app: &TestApp, sql: &str, id: i64) -> i64 {
    query(&app.db, sql, vec![id.into()]).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

async fn login(app: &TestApp, tenant: &str, username: &str) -> Json {
    app.post_json(
        "/admin-api/system/auth/login",
        &[("tenant-id", tenant)],
        &json!({"username": username, "password": "pass1234"}),
    )
    .await
}

fn token(body: &Json, name: &str) -> String {
    body["data"][name]
        .as_str()
        .unwrap_or_else(|| panic!("登录失败：{body}"))
        .to_owned()
}

async fn delete_rows(app: &TestApp) {
    for sql in [
        "DELETE FROM system_oauth2_client WHERE name = 'rust-it-edge-dup'",
        "DELETE FROM system_tenant_package WHERE name = 'rust-it-edge-pkg'",
        "DELETE FROM system_users WHERE username = 'rustedgemiss'",
    ] {
        execute(&app.db, sql, vec![]).await;
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn missing_or_duplicate_rows_fail_without_writing() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("edge");
    delete_rows(&app).await;
    fixture.cleanup(&app.db).await;
    let tenant_id = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant = tenant_id.to_string();
    let admin_id = fixture
        .user(&app.db, tenant_id, "rustedgeadm", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant_id, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant_id, admin_id, role).await;
    let plain_id = fixture
        .user(&app.db, tenant_id, "rustedgeu", "pass1234", 0)
        .await;
    let admin = login(&app, &tenant, "rustedgeadm").await;
    let admin_auth = format!("Bearer {}", token(&admin, "accessToken"));
    let plain = login(&app, &tenant, "rustedgeu").await;
    let plain_auth = format!("Bearer {}", token(&plain, "accessToken"));
    let refresh_uri = format!(
        "/admin-api/system/auth/refresh-token?refreshToken={}",
        token(&plain, "refreshToken")
    );
    let live_tokens =
        "SELECT COUNT(*) FROM system_oauth2_access_token WHERE user_id = ? AND deleted = 0";
    let mut seen: Vec<(&str, i64)> = Vec::new();

    // 重复的 default 客户端：登录、刷新都不签发
    execute(
        &app.db,
        "INSERT INTO system_oauth2_client (client_id, secret, name, logo, status, access_token_validity_seconds, \
         refresh_token_validity_seconds, redirect_uris, authorized_grant_types) \
         VALUES ('default', 'rust-it', 'rust-it-edge-dup', '', 0, 1800, 2592000, '[]', '[]')",
        vec![],
    )
    .await;
    let again = login(&app, &tenant, "rustedgeu").await;
    let refreshed = app
        .send(
            Method::POST,
            &refresh_uri,
            &[("tenant-id", tenant.as_str())],
            None,
        )
        .await;
    delete_rows(&app).await;
    seen.push(("重复客户端登录", again["code"].as_i64().unwrap()));
    seen.push(("重复客户端刷新", refreshed["code"].as_i64().unwrap()));
    seen.push((
        "重复客户端后的令牌数",
        count(&app, live_tokens, plain_id).await,
    ));

    // 切换到不存在的租户：建用户、分配菜单都失败，不留下用户
    let missing = MISSING_TENANT.to_string();
    let visit = [
        ("tenant-id", tenant.as_str()),
        ("Authorization", admin_auth.as_str()),
        ("visit-tenant-id", missing.as_str()),
    ];
    let body = json!({"username": "rustedgemiss", "nickname": "x", "password": "pass1234"});
    let created = app
        .post_json("/admin-api/system/user/create", &visit, &body)
        .await;
    seen.push(("缺租户建用户", created["code"].as_i64().unwrap()));
    let users = "SELECT COUNT(*) FROM system_users WHERE tenant_id = ?";
    seen.push(("缺租户的用户数", count(&app, users, MISSING_TENANT).await));
    let menu = query(
        &app.db,
        "SELECT id FROM system_menu WHERE deleted = 0 ORDER BY id LIMIT 1",
        vec![],
    )
    .await;
    let menu = get_int(&menu[0], "id").unwrap();
    let assign_uri = "/admin-api/system/permission/assign-role-menu";
    let assign = json!({"roleId": role, "menuIds": [menu]});
    let assigned = app.post_json(assign_uri, &visit, &assign).await;
    seen.push(("缺租户分配菜单", assigned["code"].as_i64().unwrap()));

    // 租户的套餐已被删除：不能当成空套餐清掉角色菜单
    fixture.role_menu(&app.db, tenant_id, role, menu).await;
    let package = execute(
        &app.db,
        "INSERT INTO system_tenant_package (name, status, remark, menu_ids, deleted) \
         VALUES ('rust-it-edge-pkg', 0, '', ?, b'1')",
        vec![format!("[{menu}]").into()],
    )
    .await
    .last_insert_id();
    execute(
        &app.db,
        "UPDATE system_tenant SET package_id = ? WHERE id = ?",
        vec![i64::try_from(package).unwrap().into(), tenant_id.into()],
    )
    .await;
    let own = |auth: &str| {
        [
            ("tenant-id", tenant.clone()),
            ("Authorization", auth.to_owned()),
        ]
    };
    let headers = own(&admin_auth);
    let headers = headers
        .each_ref()
        .map(|(name, value)| (*name, value.as_str()));
    let assigned = app.post_json(assign_uri, &headers, &assign).await;
    seen.push(("缺套餐分配菜单", assigned["code"].as_i64().unwrap()));
    let menus = "SELECT COUNT(*) FROM system_role_menu WHERE role_id = ? AND deleted = 0";
    seen.push(("角色菜单数", count(&app, menus, role).await));
    let headers = own(&plain_auth);
    let headers = headers
        .each_ref()
        .map(|(name, value)| (*name, value.as_str()));
    let listed = app
        .get("/admin-api/system/menu/simple-list", &headers)
        .await;
    seen.push(("缺套餐菜单列表", listed["code"].as_i64().unwrap()));

    // 用户已删除：令牌仍可退出并吊销
    execute(
        &app.db,
        "UPDATE system_users SET deleted = b'1' WHERE id = ?",
        vec![plain_id.into()],
    )
    .await;
    let logout = app
        .send(
            Method::POST,
            "/admin-api/system/auth/logout",
            &headers,
            None,
        )
        .await;
    seen.push(("已删用户退出", logout["code"].as_i64().unwrap()));
    seen.push(("退出后的令牌数", count(&app, live_tokens, plain_id).await));

    delete_rows(&app).await;
    fixture.cleanup(&app.db).await;
    assert_eq!(
        seen,
        [
            ("重复客户端登录", 500),
            ("重复客户端刷新", 500),
            ("重复客户端后的令牌数", 1),
            ("缺租户建用户", 500),
            ("缺租户的用户数", 0),
            ("缺租户分配菜单", 500),
            ("缺套餐分配菜单", 500),
            ("角色菜单数", 1),
            ("缺套餐菜单列表", 500),
            ("已删用户退出", 0),
            ("退出后的令牌数", 0),
        ]
    );
}
