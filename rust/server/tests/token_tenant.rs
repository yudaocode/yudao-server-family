//! 令牌的租户语义与签发/吊销一致性（评审防御性修复），连接真实 MySQL + Redis。
//!
//! - 刷新、退出只处理属于请求租户的令牌；跨租户时不签发、不删缓存、不记日志。
//! - 禁用用户后旧令牌失效且不能再刷新；签发与禁用并发时，结束后不留下可用令牌。
//! - `visit-tenant-id`：需要 `system:tenant:visit`，切换后按 Java 跳过权限码校验，目标租户须有效。
//!
//! 断言来源（Java 基线 `9be291b8`）：`OAuth2TokenServiceImpl`、`AdminAuthServiceImpl#logout`、
//! `TenantVisitContextInterceptor`、`SecurityFrameworkServiceImpl#hasAnyPermissions`、`TenantServiceImpl#validTenant`。

mod common;

use axum::http::Method;
use redis::AsyncCommands;
use serde_json::{Value as Json, json};

use common::{Fixture, TestApp, execute, query};

const IGNORE: &str = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis";

async fn login(app: &TestApp, tenant_id: i64, username: &str) -> (String, String) {
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &tenant_id.to_string())],
            &json!({"username": username, "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    (
        body["data"]["accessToken"].as_str().unwrap().to_owned(),
        body["data"]["refreshToken"].as_str().unwrap().to_owned(),
    )
}

async fn refresh(app: &TestApp, tenant_id: i64, refresh_token: &str) -> Json {
    app.send(
        Method::POST,
        &format!("/admin-api/system/auth/refresh-token?refreshToken={refresh_token}"),
        &[("tenant-id", &tenant_id.to_string())],
        None,
    )
    .await
}

async fn logout(app: &TestApp, tenant_id: i64, access: &str) -> Json {
    app.send(
        Method::POST,
        "/admin-api/system/auth/logout",
        &[
            ("tenant-id", &tenant_id.to_string()),
            ("Authorization", &format!("Bearer {access}")),
        ],
        None,
    )
    .await
}

async fn count(app: &TestApp, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(&app.db, sql, values).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

async fn refresh_deleted(app: &TestApp, refresh_token: &str) -> i64 {
    count(
        app,
        "SELECT CAST(deleted AS SIGNED) FROM system_oauth2_refresh_token WHERE refresh_token = ?",
        vec![refresh_token.into()],
    )
    .await
}

async fn active_access_tokens(app: &TestApp, user_id: i64) -> i64 {
    count(
        app,
        "SELECT COUNT(*) FROM system_oauth2_access_token WHERE user_id = ? AND user_type = 2 AND deleted = 0",
        vec![user_id.into()],
    )
    .await
}

async fn logout_logs(app: &TestApp, tenant_id: i64) -> i64 {
    count(
        app,
        "SELECT COUNT(*) FROM system_login_log WHERE tenant_id = ? AND log_type = 200",
        vec![tenant_id.into()],
    )
    .await
}

/// 超级管理员：角色编码 `super_admin` 拥有全部权限。
async fn super_admin(app: &TestApp, fixture: &Fixture, tenant: i64, username: &str) -> i64 {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    user
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn refresh_and_logout_only_touch_the_owning_tenant() {
    let _ = IGNORE;
    let app = TestApp::new().await;
    let fixture = Fixture::new("tok-tenant");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let user = fixture
        .user(&app.db, tenant_a, "rusttoka", "pass1234", 0)
        .await;
    let (access, refresh_token) = login(&app, tenant_a, "rusttoka").await;

    // 跨租户刷新：不签发，不改动 A 的令牌
    assert_eq!(
        refresh(&app, tenant_b, &refresh_token).await,
        json!({"code": 400, "msg": "无效的刷新令牌", "data": null})
    );
    assert_eq!(active_access_tokens(&app, user).await, 1);
    assert_eq!(refresh(&app, tenant_a, &refresh_token).await["code"], 0);
    assert_eq!(active_access_tokens(&app, user).await, 2);

    // 过期的刷新令牌：其它租户请求时不清理，本租户请求时清理并返回 401
    execute(
        &app.db,
        "UPDATE system_oauth2_refresh_token SET expires_time = '2020-01-01 00:00:00' WHERE refresh_token = ?",
        vec![refresh_token.clone().into()],
    )
    .await;
    assert_eq!(
        refresh(&app, tenant_b, &refresh_token).await["msg"],
        "无效的刷新令牌"
    );
    assert_eq!(refresh_deleted(&app, &refresh_token).await, 0);
    assert_eq!(active_access_tokens(&app, user).await, 2);
    execute(
        &app.db,
        "UPDATE system_oauth2_refresh_token SET expires_time = '2099-01-01 00:00:00' WHERE refresh_token = ?",
        vec![refresh_token.clone().into()],
    )
    .await;

    // 访问令牌过期后请求按匿名处理，退出接口不经租户比对：带 B 的租户头退出 A 的令牌
    execute(
        &app.db,
        "UPDATE system_oauth2_access_token SET expires_time = '2020-01-01 00:00:00' WHERE access_token = ?",
        vec![access.clone().into()],
    )
    .await;
    let mut redis = app.redis.clone();
    let key = format!("oauth2_access_token:{access}");
    assert!(redis.exists::<_, bool>(&key).await.unwrap());
    let before_b = logout_logs(&app, tenant_b).await;
    assert_eq!(
        logout(&app, tenant_b, &access).await,
        json!({"code": 0, "msg": "", "data": true})
    );
    assert_eq!(
        logout_logs(&app, tenant_b).await,
        before_b,
        "B 不记登出日志"
    );
    assert_eq!(
        refresh_deleted(&app, &refresh_token).await,
        0,
        "A 的刷新令牌未吊销"
    );
    assert!(
        redis.exists::<_, bool>(&key).await.unwrap(),
        "不删 A 的缓存"
    );

    // 本租户退出：吊销并记日志；重复退出不再记日志
    assert_eq!(logout(&app, tenant_a, &access).await["data"], true);
    assert_eq!(refresh_deleted(&app, &refresh_token).await, 1);
    assert_eq!(active_access_tokens(&app, user).await, 0);
    assert!(!redis.exists::<_, bool>(&key).await.unwrap());
    assert_eq!(logout_logs(&app, tenant_a).await, 1);
    assert_eq!(logout(&app, tenant_a, &access).await["data"], true);
    assert_eq!(logout_logs(&app, tenant_a).await, 1);

    fixture.cleanup(&app.db).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn disable_revokes_and_races_with_refresh_and_login() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("tok-race");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    super_admin(&app, &fixture, tenant, "rustraceadm").await;
    let user = fixture
        .user(&app.db, tenant, "rustraceu", "pass1234", 0)
        .await;
    let (admin_access, _) = login(&app, tenant, "rustraceadm").await;
    let header = tenant.to_string();
    let admin_auth = format!("Bearer {admin_access}");
    let set_status = |status: i32| {
        let app = app.clone();
        let header = header.clone();
        let admin_auth = admin_auth.clone();
        async move {
            app.send(
                Method::PUT,
                "/admin-api/system/user/update-status",
                &[
                    ("tenant-id", header.as_str()),
                    ("Authorization", admin_auth.as_str()),
                ],
                Some(&json!({"id": user, "status": status})),
            )
            .await
        }
    };

    // 顺序：禁用后旧访问令牌 401、刷新 400，且刷新没有写入新令牌（事务回滚）
    let (access, refresh_token) = login(&app, tenant, "rustraceu").await;
    assert_eq!(set_status(1).await["code"], 0);
    let info = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &[
                ("tenant-id", header.as_str()),
                ("Authorization", &format!("Bearer {access}")),
            ],
        )
        .await;
    assert_eq!(info["code"], 401);
    assert_eq!(
        refresh(&app, tenant, &refresh_token).await["msg"],
        "无效的刷新令牌"
    );
    assert_eq!(active_access_tokens(&app, user).await, 0);
    // 停用状态下的刷新令牌即使未被删除（例如由旧版本遗留），也不能签发
    execute(
        &app.db,
        "UPDATE system_oauth2_refresh_token SET deleted = 0 WHERE refresh_token = ?",
        vec![refresh_token.clone().into()],
    )
    .await;
    assert_eq!(
        refresh(&app, tenant, &refresh_token).await["msg"],
        "无效的刷新令牌"
    );
    assert_eq!(active_access_tokens(&app, user).await, 0);

    // 并发：多次刷新、登录与一次禁用同时进行，结束后不能留下未吊销的令牌
    for round in 0..5 {
        assert_eq!(set_status(0).await["code"], 0, "round {round}");
        let (_, refresh_token) = login(&app, tenant, "rustraceu").await;
        let mut tasks = Vec::new();
        for i in 0..12 {
            let app = app.clone();
            let refresh_token = refresh_token.clone();
            tasks.push(tokio::spawn(async move {
                if i % 3 == 0 {
                    app.post_json(
                        "/admin-api/system/auth/login",
                        &[("tenant-id", &tenant.to_string())],
                        &json!({"username": "rustraceu", "password": "pass1234"}),
                    )
                    .await
                } else {
                    refresh(&app, tenant, &refresh_token).await
                }
            }));
        }
        let disable = tokio::spawn(set_status(1));
        for task in tasks {
            let body = task.await.unwrap();
            let code = body["code"].as_i64().unwrap();
            assert!(
                [0, 400, 1_002_000_001, 1_002_000_000].contains(&code),
                "round {round}: {body}"
            );
        }
        assert_eq!(disable.await.unwrap()["code"], 0);
        assert_eq!(active_access_tokens(&app, user).await, 0, "round {round}");
        assert_eq!(
            count(
                &app,
                "SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE user_id = ? AND deleted = 0",
                vec![user.into()],
            )
            .await,
            0,
            "round {round}"
        );
    }

    fixture.cleanup(&app.db).await;
}

/// 退出与刷新并发：退出完成后同一刷新令牌下不留下可用的访问令牌（库与 Redis 缓存都没有）。
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn logout_racing_with_refresh_leaves_no_live_session() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("tok-logout");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustlogoutu", "pass1234", 0)
        .await;
    let header = tenant.to_string();
    let mut redis = app.redis.clone();
    for round in 0..10 {
        let (access, refresh_token) = login(&app, tenant, "rustlogoutu").await;
        let mut tasks = Vec::new();
        for _ in 0..6 {
            let app = app.clone();
            let refresh_token = refresh_token.clone();
            tasks.push(tokio::spawn(async move {
                refresh(&app, tenant, &refresh_token).await
            }));
        }
        let logout_task = {
            let app = app.clone();
            let access = access.clone();
            tokio::spawn(async move { logout(&app, tenant, &access).await })
        };
        let mut issued = vec![access];
        for task in tasks {
            let body = task.await.unwrap();
            match body["code"].as_i64().unwrap() {
                0 => issued.push(body["data"]["accessToken"].as_str().unwrap().to_owned()),
                400 => assert_eq!(body["msg"], "无效的刷新令牌", "round {round}: {body}"),
                _ => panic!("round {round}: {body}"),
            }
        }
        assert_eq!(logout_task.await.unwrap()["code"], 0, "round {round}");
        assert_eq!(
            refresh_deleted(&app, &refresh_token).await,
            1,
            "round {round}"
        );
        assert_eq!(
            count(
                &app,
                "SELECT COUNT(*) FROM system_oauth2_access_token WHERE refresh_token = ? AND deleted = 0",
                vec![refresh_token.clone().into()],
            )
            .await,
            0,
            "round {round}：退出后同组仍有访问令牌"
        );
        for token in &issued {
            let cached: Option<String> = redis
                .get(format!("oauth2_access_token:{token}"))
                .await
                .unwrap();
            assert!(cached.is_none(), "round {round}：缓存里仍有 {token}");
            let info = app
                .get(
                    "/admin-api/system/auth/get-permission-info",
                    &[
                        ("tenant-id", header.as_str()),
                        ("Authorization", &format!("Bearer {token}")),
                    ],
                )
                .await;
            assert_eq!(info["code"], 401, "round {round}: {info}");
        }
    }
    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn visit_tenant_requires_permission_and_valid_target() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("tok-visit");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let disabled = fixture.tenant(&app.db, "c", 1, "2099-01-01 00:00:00").await;
    let expired = fixture.tenant(&app.db, "d", 0, "2020-01-01 00:00:00").await;
    super_admin(&app, &fixture, tenant_a, "rustvisitadm").await;
    fixture
        .user(&app.db, tenant_b, "rustvisitb", "pass1234", 0)
        .await;
    // 普通用户：角色没有任何菜单
    let plain = fixture
        .user(&app.db, tenant_a, "rustvisitplain", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant_a, "plain", 0).await;
    fixture.user_role(&app.db, tenant_a, plain, role).await;

    let (admin, _) = login(&app, tenant_a, "rustvisitadm").await;
    let (plain_token, _) = login(&app, tenant_a, "rustvisitplain").await;
    let page = "/admin-api/system/user/page?pageNo=1&pageSize=50&username=rustvisit";
    let get = |token: String, visit: Option<i64>| {
        let app = app.clone();
        async move {
            let auth = format!("Bearer {token}");
            let header = tenant_a.to_string();
            let visit = visit.map(|id| id.to_string());
            let mut headers = vec![
                ("tenant-id", header.as_str()),
                ("Authorization", auth.as_str()),
            ];
            if let Some(visit) = &visit {
                headers.push(("visit-tenant-id", visit.as_str()));
            }
            app.get(page, &headers).await
        }
    };

    // 切换到 B：权限码按 Java 放行，看到的是 B 的数据
    let body = get(admin.clone(), Some(tenant_b)).await;
    assert_eq!(body["code"], 0, "{body}");
    let names: Vec<&str> = body["data"]["list"]
        .as_array()
        .unwrap()
        .iter()
        .map(|user| user["username"].as_str().unwrap())
        .collect();
    assert_eq!(names, ["rustvisitb"]);
    // 不切换：A 的数据
    let body = get(admin.clone(), None).await;
    let mut names: Vec<&str> = body["data"]["list"]
        .as_array()
        .unwrap()
        .iter()
        .map(|user| user["username"].as_str().unwrap())
        .collect();
    names.sort_unstable();
    assert_eq!(names, ["rustvisitadm", "rustvisitplain"]);

    // 目标租户无效：停用、过期、不存在
    let body = get(admin.clone(), Some(disabled)).await;
    assert_eq!(body["code"], 1_002_015_001, "{body}");
    let body = get(admin.clone(), Some(expired)).await;
    assert_eq!(body["code"], 1_002_015_002, "{body}");
    let body = get(admin.clone(), Some(999_999_999)).await;
    assert_eq!(body["code"], 1_002_015_000, "{body}");

    // 没有 system:tenant:visit
    assert_eq!(
        get(plain_token.clone(), Some(tenant_b)).await,
        json!({"code": 403, "msg": "您无权切换租户", "data": null})
    );
    // 访问自己的租户：不算切换，照常校验权限码
    assert_eq!(get(plain_token, Some(tenant_a)).await["code"], 403);

    fixture.cleanup(&app.db).await;
}
