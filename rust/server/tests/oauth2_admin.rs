//! OAuth2 管理端，对照 Java 9be291b8 的 `OAuth2ClientController`/`OAuth2ClientServiceImpl`、
//! `OAuth2TokenController`/`OAuth2TokenServiceImpl#getAccessTokenPage`/`AdminAuthServiceImpl#logout(token, logType)`。
//!
//! - 客户端表忽略租户，测试客户端编号以 `rust-it-o2`（顺序与表单用例为 `rust-it-o3`）开头，开始与结束时物理删除。
//! - 令牌按请求租户分页、只列未过期的；强制退出记 202 登录日志、不更新最后登录信息，不存在与别的租户的令牌照常成功且不受影响。
//! - 202 日志的用户类型取被撤销令牌，创建人、更新人与访问令牌行的删除人是当前管理员；刷新令牌按条件删除，不填充。
//! - 处理顺序同 Spring MVC：参数绑定与校验（400）在 `@PreAuthorize`（403）之前；删除接口也收表单请求体。
//! - 访问日志不记凭据：`accessToken`、`accessTokens` 在入口脱敏，认证层提前拒绝的请求同样适用（只用合成占位值）。

mod common;

use axum::body::Body;
use axum::http::{Method, Request, header};
use common::{Fixture, TestApp, execute, query};
use redis::AsyncCommands;
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};

const PREFIX: &str = "rust-it-o2";
const MISSING: i64 = 987_654_321_013;

struct Session {
    tenant: String,
    auth: String,
    token: String,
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

    /// 原样发送 JSON 文本：保留 `serde_json::Value` 写不出的数字字面量（如小于 i64 下限的整数）。
    async fn send_text(&self, app: &TestApp, method: Method, uri: &str, body: String) -> Json {
        let mut request = Request::builder()
            .method(method)
            .uri(uri)
            .header(header::CONTENT_TYPE, "application/json");
        for (name, value) in self.headers() {
            request = request.header(name, value);
        }
        app.call(request.body(Body::from(body)).unwrap()).await
    }

    async fn delete(&self, app: &TestApp, uri: &str) -> Json {
        app.send(Method::DELETE, uri, &self.headers(), None).await
    }

    /// `application/x-www-form-urlencoded` 请求体的 DELETE（Spring `FormContentFilter` 合并进请求参数）。
    async fn delete_form(&self, app: &TestApp, uri: &str, form: &str) -> Json {
        app.call(form_request(uri, &self.headers(), form)).await
    }
}

fn form_request(uri: &str, headers: &[(&str, &str)], form: &str) -> Request<Body> {
    let mut request = Request::builder().method(Method::DELETE).uri(uri);
    for (name, value) in headers {
        request = request.header(*name, *value);
    }
    request
        .header(header::CONTENT_TYPE, "application/x-www-form-urlencoded")
        .body(Body::from(form.to_owned()))
        .unwrap()
}

async fn login(app: &TestApp, tenant_id: i64, username: &str) -> Session {
    let tenant = tenant_id.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": username, "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    let token = body["data"]["accessToken"].as_str().unwrap().to_owned();
    Session {
        tenant,
        auth: format!("Bearer {token}"),
        token,
    }
}

/// 租户内的用户，`super_admin` 编码的角色即超级管理员；`plain` 不挂角色。
async fn user(app: &TestApp, fixture: &Fixture, tenant: i64, username: &str, admin: bool) -> i64 {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    if admin {
        let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
        fixture.user_role(&app.db, tenant, user, role).await;
    }
    user
}

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

fn as_id(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|value| value.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号：{value}"))
}

fn assert_error(body: &Json, code: i64, msg: &str) {
    assert_eq!(
        (&body["code"], &body["msg"]),
        (&json!(code), &json!(msg)),
        "{body}"
    );
}

async fn scalar(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> Option<String> {
    query(db, sql, values)
        .await
        .first()
        .and_then(|row| row.try_get_by_index::<Option<String>>(0).unwrap())
}

async fn count(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(db, sql, values).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

async fn cleanup_clients(db: &DatabaseConnection, prefix: &str) {
    execute(
        db,
        "DELETE FROM system_oauth2_client WHERE client_id LIKE ?",
        vec![format!("{prefix}%").into()],
    )
    .await;
}

fn client_body(client_id: &str) -> Json {
    json!({
        "clientId": client_id,
        "secret": "s3cr3t",
        "name": format!("{client_id}-name"),
        "logo": "https://example.com/logo.png",
        "description": "描述",
        "status": 0,
        "accessTokenValiditySeconds": 1800,
        "refreshTokenValiditySeconds": 43200,
        "redirectUris": ["https://example.com/cb"],
        "authorizedGrantTypes": ["password", "refresh_token"],
        "scopes": ["user.read", null],
        "autoApproveScopes": [],
        "authorities": ["system:user:query"],
        "resourceIds": ["1024"],
        "additionalInformation": " {\"yunai\": true} "
    })
}

/// `body` 的 `key` 换成原样的数字字面量后的 JSON 文本。
fn with_literal(body: Json, key: &str, literal: &str) -> String {
    serde_json::to_string(&with(body, key, json!("@literal@")))
        .unwrap()
        .replace("\"@literal@\"", literal)
}

fn with(mut body: Json, key: &str, value: Json) -> Json {
    if value.is_null() && key.starts_with('-') {
        body.as_object_mut().unwrap().remove(&key[1..]);
    } else {
        body[key] = value;
    }
    body
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn oauth2_client_matches_java() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("o2c");
    fixture.cleanup(&app.db).await;
    cleanup_clients(&app.db, PREFIX).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let creator = user(&app, &fixture, tenant, "rusto2ca", true).await;
    let deleter = user(&app, &fixture, tenant, "rusto2cb", true).await;
    user(&app, &fixture, tenant, "rusto2cc", false).await;
    let admin = login(&app, tenant, "rusto2ca").await;
    let other = login(&app, tenant, "rusto2cb").await;
    let plain = login(&app, tenant, "rusto2cc").await;
    let create = |body: Json| {
        let (app, admin) = (&app, &admin);
        async move {
            admin
                .send(
                    app,
                    Method::POST,
                    "/admin-api/system/oauth2-client/create",
                    body,
                )
                .await
        }
    };
    let update = |body: Json| {
        let (app, admin) = (&app, &admin);
        async move {
            admin
                .send(
                    app,
                    Method::PUT,
                    "/admin-api/system/oauth2-client/update",
                    body,
                )
                .await
        }
    };
    let c1 = format!("{PREFIX}-1");

    // 单字段校验（OAuth2ClientSaveReqVO）
    let cases = [
        ("-clientId", Json::Null, "客户端编号不能为空"),
        ("-secret", Json::Null, "客户端密钥不能为空"),
        ("logo", json!("not a url"), "应用图标的地址不正确"),
        (
            "-accessTokenValiditySeconds",
            Json::Null,
            "访问令牌的有效期不能为空",
        ),
        ("-redirectUris", Json::Null, "可重定向的 URI 地址不能为空"),
        ("redirectUris", json!([""]), "重定向的 URI 不能为空"),
        (
            "redirectUris",
            json!(["example.com/cb"]),
            "重定向的 URI 格式不正确",
        ),
        ("-authorizedGrantTypes", Json::Null, "授权类型不能为空"),
        (
            "additionalInformation",
            json!("yunai"),
            "附加信息必须是 JSON 格式",
        ),
        (
            "additionalInformation",
            json!("{"),
            "附加信息必须是 JSON 格式",
        ),
    ];
    for (key, value, msg) in cases {
        let body = create(with(client_body(&c1), key, value)).await;
        assert_error(&body, 400, &format!("请求参数不正确:{msg}"));
    }
    // hutool isTypeJSON 只看首尾：`{not json}`、`[,]` 通过；空串通过
    let loose = format!("{PREFIX}-loose");
    let id = as_id(ok(&create(with(
        client_body(&loose),
        "additionalInformation",
        json!("{not json}"),
    ))
    .await));
    assert!(id > 0);

    // 创建：client_id 唯一（含种子 default）
    let id1 = as_id(ok(&create(client_body(&c1)).await));
    assert_error(
        &create(client_body(&c1)).await,
        1_002_020_001,
        "OAuth2 客户端编号已存在",
    );
    assert_error(
        &create(client_body("default")).await,
        1_002_020_001,
        "OAuth2 客户端编号已存在",
    );
    // 列表列按 JacksonTypeHandler 写紧凑 JSON 数组，null 成员保留；审计字段为当前用户
    let stored = query(
        &app.db,
        "SELECT scopes, auto_approve_scopes, redirect_uris, creator, updater FROM system_oauth2_client WHERE id = ?",
        vec![id1.into()],
    )
    .await;
    let row = &stored[0];
    assert_eq!(
        row.try_get::<String>("", "scopes").unwrap(),
        r#"["user.read",null]"#
    );
    assert_eq!(
        row.try_get::<String>("", "auto_approve_scopes").unwrap(),
        "[]"
    );
    assert_eq!(
        row.try_get::<String>("", "redirect_uris").unwrap(),
        r#"["https://example.com/cb"]"#
    );
    assert_eq!(
        row.try_get::<Option<String>>("", "creator").unwrap(),
        Some(creator.to_string())
    );

    // 读取：字段与 Java OAuth2ClientRespVO 一致，返回密钥
    let got = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-client/get?id={id1}"),
        )
        .await;
    let got = ok(&got);
    let mut keys: Vec<&str> = got
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    keys.sort_unstable();
    assert_eq!(
        keys,
        [
            "accessTokenValiditySeconds",
            "additionalInformation",
            "authorities",
            "authorizedGrantTypes",
            "autoApproveScopes",
            "clientId",
            "createTime",
            "description",
            "id",
            "logo",
            "name",
            "redirectUris",
            "refreshTokenValiditySeconds",
            "resourceIds",
            "scopes",
            "secret",
            "status",
        ]
    );
    assert_eq!(got["secret"], "s3cr3t");
    assert_eq!(got["scopes"], json!(["user.read", null]));
    assert_eq!(got["additionalInformation"], " {\"yunai\": true} ");
    // 不存在：data 为 null
    let missing = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-client/get?id={MISSING}"),
        )
        .await;
    assert_eq!(ok(&missing), &Json::Null);

    // 历史数据：列表列里的数字与布尔按文本读出
    execute(
        &app.db,
        "UPDATE system_oauth2_client SET resource_ids = '[1, true, null]' WHERE id = ?",
        vec![id1.into()],
    )
    .await;
    let got = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-client/get?id={id1}"),
        )
        .await;
    assert_eq!(ok(&got)["resourceIds"], json!(["1", "true", null]));

    // 修改：只写非 null 字段；编号为空或不存在报不存在；client_id 被别的客户端占用
    let c2 = format!("{PREFIX}-2");
    let id2 = as_id(ok(&create(client_body(&c2)).await));
    let changed = json!({
        "id": id1, "clientId": c1, "secret": "n3w", "name": format!("{PREFIX}-renamed"),
        "logo": "https://example.com/new.png", "status": 1, "accessTokenValiditySeconds": 60,
        "refreshTokenValiditySeconds": 120, "redirectUris": ["https://example.com/new"],
        "authorizedGrantTypes": ["authorization_code"]
    });
    ok(&other
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/oauth2-client/update",
            changed.clone(),
        )
        .await);
    let got = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-client/get?id={id1}"),
        )
        .await;
    let got = ok(&got);
    assert_eq!(got["secret"], "n3w");
    assert_eq!(got["status"], 1);
    assert_eq!(got["redirectUris"], json!(["https://example.com/new"]));
    assert_eq!(got["description"], "描述", "null 字段不更新");
    assert_eq!(got["scopes"], json!(["user.read", null]), "null 字段不更新");
    assert_eq!(
        scalar(
            &app.db,
            "SELECT updater FROM system_oauth2_client WHERE id = ?",
            vec![id1.into()]
        )
        .await,
        Some(deleter.to_string())
    );
    assert_error(
        &update(with(changed.clone(), "clientId", json!(c2))).await,
        1_002_020_001,
        "OAuth2 客户端编号已存在",
    );
    assert_error(
        &update(with(changed.clone(), "id", json!(MISSING))).await,
        1_002_020_000,
        "OAuth2 客户端不存在",
    );
    assert_error(
        &update(with(changed.clone(), "-id", Json::Null)).await,
        1_002_020_000,
        "OAuth2 客户端不存在",
    );

    // 分页：name LIKE、status =、id 倒序
    let page = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-client/page?pageNo=1&pageSize=10&name={PREFIX}"),
        )
        .await;
    let page = ok(&page);
    let ids: Vec<i64> = page["list"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| as_id(&item["id"]))
        .collect();
    assert_eq!(ids, [id2, id1, id]);
    assert_eq!(page["total"], 3);
    let page = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-client/page?name={PREFIX}&status=1"),
        )
        .await;
    let ids: Vec<i64> = ok(&page)["list"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| as_id(&item["id"]))
        .collect();
    assert_eq!(ids, [id1]);

    // 权限：无权限 403
    assert_error(
        &plain
            .get(&app, "/admin-api/system/oauth2-client/page")
            .await,
        403,
        "没有该操作权限",
    );
    assert_error(
        &plain
            .send(
                &app,
                Method::POST,
                "/admin-api/system/oauth2-client/create",
                client_body(&c1),
            )
            .await,
        403,
        "没有该操作权限",
    );

    // 单删：不存在报错；删除写删除人
    assert_error(
        &admin
            .delete(
                &app,
                &format!("/admin-api/system/oauth2-client/delete?id={MISSING}"),
            )
            .await,
        1_002_020_000,
        "OAuth2 客户端不存在",
    );
    ok(&other
        .delete(
            &app,
            &format!("/admin-api/system/oauth2-client/delete?id={id2}"),
        )
        .await);
    let row = &query(
        &app.db,
        "SELECT CAST(deleted AS SIGNED) AS deleted, updater FROM system_oauth2_client WHERE id = ?",
        vec![id2.into()],
    )
    .await[0];
    assert_eq!(common::get_int(row, "deleted"), Some(1));
    assert_eq!(
        row.try_get::<Option<String>>("", "updater").unwrap(),
        Some(deleter.to_string())
    );
    let missing = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-client/get?id={id2}"),
        )
        .await;
    assert_eq!(ok(&missing), &Json::Null);
    // 批删：不校验存在；空集合照常成功
    ok(&admin
        .delete(
            &app,
            &format!("/admin-api/system/oauth2-client/delete-list?ids={id1},{MISSING}"),
        )
        .await);
    ok(&admin
        .delete(&app, "/admin-api/system/oauth2-client/delete-list?ids=")
        .await);
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_oauth2_client WHERE client_id LIKE ? AND deleted = 0",
            vec![format!("{PREFIX}%").into()],
        )
        .await,
        1
    );
    assert_eq!(
        scalar(
            &app.db,
            "SELECT updater FROM system_oauth2_client WHERE id = ?",
            vec![id1.into()]
        )
        .await,
        Some(creator.to_string())
    );

    cleanup_clients(&app.db, PREFIX).await;
    fixture.cleanup(&app.db).await;
}

fn page_tokens(page: &Json) -> Vec<String> {
    ok(page)["list"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| item["accessToken"].as_str().unwrap().to_owned())
        .collect()
}

async fn logout_logs(db: &DatabaseConnection, tenant: i64, user_id: i64) -> i64 {
    count(
        db,
        "SELECT COUNT(*) FROM system_login_log WHERE tenant_id = ? AND user_id = ? AND log_type = 202 AND result = 0",
        vec![tenant.into(), user_id.into()],
    )
    .await
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn oauth2_token_matches_java() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("o2t");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let admin_id = user(&app, &fixture, tenant_a, "rusto2ta", true).await;
    let victim = user(&app, &fixture, tenant_a, "rusto2tv", false).await;
    user(&app, &fixture, tenant_b, "rusto2tb", true).await;
    let admin = login(&app, tenant_a, "rusto2ta").await;
    let v1 = login(&app, tenant_a, "rusto2tv").await;
    let v2 = login(&app, tenant_a, "rusto2tv").await;
    let v3 = login(&app, tenant_a, "rusto2tv").await;
    let foreign = login(&app, tenant_b, "rusto2tb").await;
    let login_date = || async {
        query(
            &app.db,
            "SELECT login_date FROM system_users WHERE id = ?",
            vec![victim.into()],
        )
        .await[0]
            .try_get::<Option<chrono::NaiveDateTime>>("", "login_date")
            .unwrap()
    };
    let before = login_date().await;
    assert!(before.is_some(), "登录后写了最后登录时间");

    // 分页：请求租户内、未过期、id 倒序；按用户、用户类型、客户端编号（LIKE）过滤
    let page = admin
        .get(&app, "/admin-api/system/oauth2-token/page?pageSize=100")
        .await;
    let tokens = page_tokens(&page);
    assert!(!tokens.contains(&foreign.token), "别的租户的令牌不列出");
    assert_eq!(ok(&page)["total"], 4);
    let ids: Vec<i64> = ok(&page)["list"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| as_id(&item["id"]))
        .collect();
    assert!(ids.windows(2).all(|pair| pair[0] > pair[1]), "{ids:?}");
    let item = &ok(&page)["list"][0];
    let mut keys: Vec<&str> = item
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    keys.sort_unstable();
    assert_eq!(
        keys,
        [
            "accessToken",
            "clientId",
            "createTime",
            "expiresTime",
            "id",
            "refreshToken",
            "userId",
            "userType"
        ]
    );
    let page = admin
        .get(
            &app,
            &format!(
                "/admin-api/system/oauth2-token/page?userId={victim}&userType=2&clientId=efau"
            ),
        )
        .await;
    let mut tokens = page_tokens(&page);
    tokens.sort();
    let mut expected = vec![v1.token.clone(), v2.token.clone(), v3.token.clone()];
    expected.sort();
    assert_eq!(tokens, expected);
    let page = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-token/page?userId={victim}&userType=1"),
        )
        .await;
    assert_eq!(ok(&page)["total"], 0);
    // 过期的不列出
    execute(
        &app.db,
        "UPDATE system_oauth2_access_token SET expires_time = ? WHERE access_token = ?",
        vec![
            chrono::NaiveDate::from_ymd_opt(2020, 1, 1)
                .unwrap()
                .and_hms_opt(0, 0, 0)
                .unwrap()
                .into(),
            v3.token.clone().into(),
        ],
    )
    .await;
    let page = admin
        .get(
            &app,
            &format!("/admin-api/system/oauth2-token/page?userId={victim}"),
        )
        .await;
    assert!(!page_tokens(&page).contains(&v3.token));

    // 强制退出：令牌失效、记 202 日志、不更新最后登录信息；同租户只删目标的缓存
    let mut redis = app.redis.clone();
    let cached = |token: &str| format!("oauth2_access_token:{token}");
    assert!(redis.exists::<_, bool>(cached(&v1.token)).await.unwrap());
    assert!(redis.exists::<_, bool>(cached(&admin.token)).await.unwrap());
    execute(
        &app.db,
        "UPDATE system_oauth2_access_token SET update_time = ? WHERE access_token = ?",
        vec![
            chrono::NaiveDate::from_ymd_opt(2020, 1, 1)
                .unwrap()
                .and_hms_opt(0, 0, 0)
                .unwrap()
                .into(),
            v1.token.clone().into(),
        ],
    )
    .await;
    let refresh_of = |token: &str| {
        let (db, token) = (&app.db, token.to_owned());
        async move {
            query(
                db,
                "SELECT r.updater, CAST(r.deleted AS SIGNED) AS deleted FROM system_oauth2_refresh_token r \
                 JOIN system_oauth2_access_token a ON a.refresh_token = r.refresh_token WHERE a.access_token = ?",
                vec![token.into()],
            )
            .await
            .iter()
            .map(|row| {
                (
                    row.try_get::<Option<String>>("", "updater").unwrap(),
                    common::get_int(row, "deleted"),
                )
            })
            .next()
            .unwrap()
        }
    };
    let (refresh_updater, _) = refresh_of(&v1.token).await;
    ok(&admin
        .delete(
            &app,
            &format!(
                "/admin-api/system/oauth2-token/delete?accessToken={}",
                v1.token
            ),
        )
        .await);
    assert_error(
        &v1.get(&app, "/admin-api/system/auth/get-permission-info")
            .await,
        401,
        "账号未登录",
    );
    assert_eq!(logout_logs(&app.db, tenant_a, victim).await, 1);
    let username = scalar(
        &app.db,
        "SELECT username FROM system_login_log WHERE tenant_id = ? AND user_id = ? AND log_type = 202",
        vec![tenant_a.into(), victim.into()],
    )
    .await;
    assert_eq!(username.as_deref(), Some("rusto2tv"));
    assert_eq!(login_date().await, before);
    let log = &query(
        &app.db,
        "SELECT user_type, creator, updater FROM system_login_log WHERE tenant_id = ? AND user_id = ? AND log_type = 202",
        vec![tenant_a.into(), victim.into()],
    )
    .await[0];
    assert_eq!(common::get_int(log, "user_type"), Some(2));
    for column in ["creator", "updater"] {
        assert_eq!(
            log.try_get::<Option<String>>("", column).unwrap(),
            Some(admin_id.to_string()),
            "202 日志的 {column} 是当前管理员"
        );
    }
    // 访问令牌行按 deleteById 填充删除人与更新时间；刷新令牌按条件删除，不填充
    let row = &query(
        &app.db,
        "SELECT updater, update_time, CAST(deleted AS SIGNED) AS deleted FROM system_oauth2_access_token WHERE access_token = ?",
        vec![v1.token.clone().into()],
    )
    .await[0];
    assert_eq!(common::get_int(row, "deleted"), Some(1));
    assert_eq!(
        row.try_get::<Option<String>>("", "updater").unwrap(),
        Some(admin_id.to_string())
    );
    let deleted_at = row
        .try_get::<chrono::NaiveDateTime>("", "update_time")
        .unwrap();
    assert!(
        deleted_at.and_utc().timestamp() > 1_600_000_000,
        "{deleted_at}"
    );
    assert_eq!(refresh_of(&v1.token).await, (refresh_updater, Some(1)));
    assert!(!redis.exists::<_, bool>(cached(&v1.token)).await.unwrap());
    assert!(redis.exists::<_, bool>(cached(&admin.token)).await.unwrap());
    ok(&admin
        .get(&app, "/admin-api/system/auth/get-permission-info")
        .await);
    // 不存在的令牌：照常成功，不记日志
    ok(&admin
        .delete(
            &app,
            "/admin-api/system/oauth2-token/delete?accessToken=rust-it-o2-missing",
        )
        .await);
    // 别的租户的令牌：照常成功，令牌仍可用
    ok(&admin
        .delete(
            &app,
            &format!(
                "/admin-api/system/oauth2-token/delete?accessToken={}",
                foreign.token
            ),
        )
        .await);
    assert_eq!(
        ok(&foreign
            .get(&app, "/admin-api/system/auth/get-permission-info")
            .await)["user"]["nickname"],
        json!(format!("{}-nick", fixture.tag))
    );
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_login_log WHERE tenant_id = ? AND log_type = 202",
            vec![tenant_b.into()],
        )
        .await,
        0
    );
    // 批量：逐个退出；不存在的跳过
    ok(&admin
        .delete(
            &app,
            &format!(
                "/admin-api/system/oauth2-token/delete-list?accessTokens={},%20rust-it-o2-missing%20,{}",
                v2.token, v3.token
            ),
        )
        .await);
    assert_error(
        &v2.get(&app, "/admin-api/system/auth/get-permission-info")
            .await,
        401,
        "账号未登录",
    );
    assert_eq!(logout_logs(&app.db, tenant_a, victim).await, 3);
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_oauth2_access_token WHERE user_id = ? AND deleted = 0",
            vec![victim.into()],
        )
        .await,
        0
    );
    // 缺参、无权限
    assert_error(
        &admin
            .delete(&app, "/admin-api/system/oauth2-token/delete")
            .await,
        400,
        "请求参数缺失:accessToken",
    );
    assert_error(
        &admin
            .delete(&app, "/admin-api/system/oauth2-token/delete-list")
            .await,
        400,
        "请求参数缺失:accessTokens",
    );
    ok(&admin
        .delete(
            &app,
            "/admin-api/system/oauth2-token/delete-list?accessTokens=",
        )
        .await);
    let plain = login(&app, tenant_a, "rusto2tv").await;
    assert_error(
        &plain.get(&app, "/admin-api/system/oauth2-token/page").await,
        403,
        "没有该操作权限",
    );
    assert_error(
        &plain
            .delete(
                &app,
                &format!(
                    "/admin-api/system/oauth2-token/delete?accessToken={}",
                    admin.token
                ),
            )
            .await,
        403,
        "没有该操作权限",
    );

    // 强制退出的令牌不进访问日志：`accessToken`、`accessTokens` 都是访问日志入口的内置脱敏字段（异步写入）
    let mut logged = Vec::new();
    for _ in 0..50 {
        logged = query(
            &app.db,
            "SELECT request_params FROM infra_api_access_log WHERE tenant_id = ? AND request_url LIKE ?",
            vec![tenant_a.into(), "/admin-api/system/oauth2-token/delete%".into()],
        )
        .await
        .iter()
        .map(|row| row.try_get::<String>("", "request_params").unwrap())
        .collect::<Vec<_>>();
        // 至少四次成功的强制退出（单个三次、批量一次）已落库
        if logged.len() >= 4 {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    assert!(logged.len() >= 4, "{logged:?}");
    for params in &logged {
        for token in [
            &v1.token,
            &v2.token,
            &v3.token,
            &foreign.token,
            &admin.token,
        ] {
            assert!(!params.contains(token.as_str()), "{params}");
        }
    }

    fixture.cleanup(&app.db).await;
}

/// 访问日志异步写入：等到请求参数含 `marker` 的记录不少于 `at_least` 条，返回这些请求参数。
async fn logged_params(db: &DatabaseConnection, marker: &str, at_least: usize) -> Vec<String> {
    let mut logged = Vec::new();
    for _ in 0..50 {
        logged = query(
            db,
            "SELECT request_params FROM infra_api_access_log WHERE request_params LIKE ?",
            vec![format!("%{marker}%").into()],
        )
        .await
        .iter()
        .map(|row| row.try_get::<String>("", "request_params").unwrap())
        .collect::<Vec<_>>();
        if logged.len() >= at_least {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    assert!(logged.len() >= at_least, "{marker}: {logged:?}");
    logged
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn oauth2_admin_order_form_and_audit_match_java() {
    // 与 `oauth2_client_matches_java` 并行运行：客户端用另一个前缀，互不清理、不进对方的分页
    const CLIENTS: &str = "rust-it-o3";
    const MEMBER: i64 = 987_654_321_099;
    const PLACEHOLDER: &str = "fixture-credential-placeholder";
    let app = TestApp::new().await;
    let fixture = Fixture::new("o2x");
    fixture.cleanup(&app.db).await;
    cleanup_clients(&app.db, CLIENTS).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin_id = user(&app, &fixture, tenant, "rusto2xa", true).await;
    let victim = user(&app, &fixture, tenant, "rusto2xv", false).await;
    user(&app, &fixture, tenant, "rusto2xm", false).await;
    let admin = login(&app, tenant, "rusto2xa").await;
    let plain = login(&app, tenant, "rusto2xv").await;
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .subsec_nanos();
    let marker = format!(
        "{CLIENTS}-mark-{:06x}",
        (nanos ^ std::process::id()) & 0xff_ffff
    );
    let client_uri = |action: &str| format!("/admin-api/system/oauth2-client/{action}");
    let token_uri = |action: &str| format!("/admin-api/system/oauth2-token/{action}");

    // 顺序：缺参、类型错误、@Valid 失败先报 400，无权限的用户也一样；参数齐全才判权限（403）
    for (action, msg) in [
        ("delete", "请求参数缺失:id"),
        ("delete-list", "请求参数缺失:ids"),
    ] {
        assert_error(&plain.delete(&app, &client_uri(action)).await, 400, msg);
    }
    for (action, msg) in [
        ("delete", "请求参数缺失:accessToken"),
        ("delete-list", "请求参数缺失:accessTokens"),
    ] {
        assert_error(&plain.delete(&app, &token_uri(action)).await, 400, msg);
    }
    assert_error(
        &plain.get(&app, &client_uri("get")).await,
        400,
        "请求参数缺失:id",
    );
    for uri in [
        client_uri("get?id=abc"),
        client_uri("page?status=abc"),
        token_uri("page?userId=abc"),
    ] {
        assert_eq!(plain.get(&app, &uri).await["code"], 400, "{uri}");
    }
    for uri in [
        client_uri("page?pageSize=201"),
        token_uri("page?pageSize=201"),
    ] {
        assert_error(
            &plain.get(&app, &uri).await,
            400,
            "请求参数不正确:每页条数最大值为 200",
        );
    }
    let c_order = format!("{CLIENTS}-order");
    assert_error(
        &plain
            .send(
                &app,
                Method::POST,
                &client_uri("create"),
                with(client_body(&c_order), "-clientId", Json::Null),
            )
            .await,
        400,
        "请求参数不正确:客户端编号不能为空",
    );
    assert_error(
        &plain
            .send(
                &app,
                Method::PUT,
                &client_uri("update"),
                with(client_body(&c_order), "-secret", Json::Null),
            )
            .await,
        400,
        "请求参数不正确:客户端密钥不能为空",
    );
    for uri in [
        client_uri(&format!("delete?id={MISSING}")),
        client_uri(&format!("delete-list?ids={MISSING}")),
        token_uri("delete?accessToken=rust-it-o2-missing"),
        token_uri("delete-list?accessTokens=rust-it-o2-missing"),
    ] {
        assert_error(&plain.delete(&app, &uri).await, 403, "没有该操作权限");
    }
    for uri in [
        client_uri(&format!("get?id={MISSING}")),
        client_uri("page"),
        token_uri("page"),
    ] {
        assert_error(&plain.get(&app, &uri).await, 403, "没有该操作权限");
    }
    assert_error(
        &plain
            .send(
                &app,
                Method::POST,
                &client_uri("create"),
                client_body(&c_order),
            )
            .await,
        403,
        "没有该操作权限",
    );

    // 状态超出列范围：同 Java 由数据库拒绝，系统异常，不写入、不修改
    let c_status = format!("{CLIENTS}-status");
    assert_error(
        &admin
            .send(
                &app,
                Method::POST,
                &client_uri("create"),
                with(client_body(&c_status), "status", json!(40_000)),
            )
            .await,
        500,
        "系统异常",
    );
    let status_rows = || {
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_oauth2_client WHERE client_id = ?",
            vec![c_status.clone().into()],
        )
    };
    assert_eq!(status_rows().await, 0);
    let status_id = as_id(ok(&admin
        .send(
            &app,
            Method::POST,
            &client_uri("create"),
            client_body(&c_status),
        )
        .await));
    let changed = with(
        with(client_body(&c_status), "id", json!(status_id)),
        "status",
        json!(40_000),
    );
    assert_error(
        &admin
            .send(&app, Method::PUT, &client_uri("update"), changed)
            .await,
        500,
        "系统异常",
    );
    let got = admin
        .get(&app, &client_uri(&format!("get?id={status_id}")))
        .await;
    assert_eq!(ok(&got)["status"], 0);
    assert_eq!(status_rows().await, 1);
    // 200 超出 MySQL `tinyint`、在 PostgreSQL `int2` 之内：MySQL 系统异常且不改，PostgreSQL 照写
    let changed = with(
        with(client_body(&c_status), "id", json!(status_id)),
        "status",
        json!(200),
    );
    let response = admin
        .send(&app, Method::PUT, &client_uri("update"), changed)
        .await;
    let expected = if common::is_postgres(&app.db) {
        ok(&response);
        200
    } else {
        assert_error(&response, 500, "系统异常");
        0
    };
    let got = admin
        .get(&app, &client_uri(&format!("get?id={status_id}")))
        .await;
    assert_eq!(ok(&got)["status"], expected);

    // 数值、列表字段按 Jackson 2.21.4 绑定（JDK 17 实测）：小数截断，越界为系统异常；
    // 字符串数值不是整数、列表收空白串为类型错误（带值），单值、成员为数组为类型错误（带路径）
    let c_bind = format!("{CLIENTS}-bind");
    for (key, value, code, msg) in [
        ("redirectUris", json!(""), 400, "请求参数类型错误:"),
        ("scopes", json!(" "), 400, "请求参数类型错误:"),
        (
            "redirectUris",
            json!("https://example.com/cb"),
            400,
            "请求参数类型错误:redirectUris",
        ),
        ("scopes", json!([["x"]]), 400, "请求参数类型错误:scopes[0]"),
        (
            "accessTokenValiditySeconds",
            json!("1800.0"),
            400,
            "请求参数类型错误:1800.0",
        ),
        (
            "accessTokenValiditySeconds",
            json!(true),
            400,
            "请求参数类型错误:accessTokenValiditySeconds",
        ),
        (
            "refreshTokenValiditySeconds",
            json!(" "),
            400,
            "请求参数不正确:刷新令牌的有效期不能为空",
        ),
        ("status", json!(1e20), 500, "系统异常"),
        // 文本 null 只认去空白后的小写 `null`；Unicode 数字按 `Integer.parseInt` 仍要在范围内
        ("status", json!("NULL"), 400, "请求参数类型错误:NULL"),
        (
            "status",
            json!(" null "),
            400,
            "请求参数不正确:状态不能为空",
        ),
        (
            "accessTokenValiditySeconds",
            json!("２１４７４８３６４８"),
            400,
            "请求参数类型错误:２１４７４８３６４８",
        ),
        (
            "accessTokenValiditySeconds",
            json!(2_147_483_648_i64),
            500,
            "系统异常",
        ),
    ] {
        assert_error(
            &admin
                .send(
                    &app,
                    Method::POST,
                    &client_uri("create"),
                    with(client_body(&c_bind), key, value.clone()),
                )
                .await,
            code,
            msg,
        );
        assert_eq!(
            count(
                &app.db,
                "SELECT COUNT(*) FROM system_oauth2_client WHERE client_id = ?",
                vec![c_bind.clone().into()],
            )
            .await,
            0,
            "{key}={value}"
        );
    }
    let bind_id = as_id(ok(&admin
        .send(
            &app,
            Method::POST,
            &client_uri("create"),
            with(
                with(
                    with(
                        client_body(&c_bind),
                        "accessTokenValiditySeconds",
                        json!(1800.9),
                    ),
                    "refreshTokenValiditySeconds",
                    json!(" 600 "),
                ),
                "status",
                json!(1.0),
            ),
        )
        .await));
    let got = admin
        .get(&app, &client_uri(&format!("get?id={bind_id}")))
        .await;
    let got = ok(&got);
    assert_eq!(
        (
            &got["accessTokenValiditySeconds"],
            &got["refreshTokenValiditySeconds"],
            &got["status"]
        ),
        (&json!(1800), &json!(600), &json!(1))
    );
    // 编号收小数同样截断：`id + 0.5` 更新的是 `id` 这一行
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &client_uri("update"),
            with(
                with(client_body(&c_bind), "id", json!(bind_id as f64 + 0.5)),
                "accessTokenValiditySeconds",
                json!(-1.5),
            ),
        )
        .await);
    let got = admin
        .get(&app, &client_uri(&format!("get?id={bind_id}")))
        .await;
    let got = ok(&got);
    assert_eq!(
        (
            &got["accessTokenValiditySeconds"],
            &got["refreshTokenValiditySeconds"],
            &got["status"]
        ),
        (&json!(-1), &json!(43200), &json!(0))
    );
    // 编号小于 i64 下限：整数字面量是 Jackson 越界报错（500）；同值的浮点字面量舍入成 Long.MIN_VALUE，按不存在处理
    assert_error(
        &admin
            .send_text(
                &app,
                Method::PUT,
                &client_uri("update"),
                with_literal(client_body(&c_bind), "id", "-9223372036854775809"),
            )
            .await,
        500,
        "系统异常",
    );
    assert_error(
        &admin
            .send_text(
                &app,
                Method::PUT,
                &client_uri("update"),
                with_literal(client_body(&c_bind), "id", "-9223372036854775809.0"),
            )
            .await,
        1_002_020_000,
        "OAuth2 客户端不存在",
    );
    // 文本数字按 `Integer.parseInt`：全角与阿拉伯-印度数字也收
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &client_uri("update"),
            with(
                with(
                    with(client_body(&c_bind), "id", json!(bind_id.to_string())),
                    "accessTokenValiditySeconds",
                    json!("１８００"),
                ),
                "refreshTokenValiditySeconds",
                json!(" ٦٠٠ "),
            ),
        )
        .await);
    let got = admin
        .get(&app, &client_uri(&format!("get?id={bind_id}")))
        .await;
    let got = ok(&got);
    assert_eq!(
        (
            &got["accessTokenValiditySeconds"],
            &got["refreshTokenValiditySeconds"],
        ),
        (&json!(1800), &json!(600))
    );

    // 表单请求体：四个删除接口都收；查询串与表单同名时取查询串的值
    let mut form_ids = Vec::new();
    for n in 0..3 {
        form_ids.push(as_id(ok(&admin
            .send(
                &app,
                Method::POST,
                &client_uri("create"),
                client_body(&format!("{CLIENTS}-form-{n}")),
            )
            .await)));
    }
    ok(&admin
        .delete_form(&app, &client_uri("delete"), &format!("id={}", form_ids[0]))
        .await);
    ok(&admin
        .delete_form(
            &app,
            &client_uri(&format!("delete?id={}", form_ids[1])),
            &format!("id={MISSING}"),
        )
        .await);
    ok(&admin
        .delete_form(
            &app,
            &client_uri("delete-list"),
            &format!("ids={}", form_ids[2]),
        )
        .await);
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_oauth2_client WHERE client_id LIKE ? AND deleted = 0",
            vec![format!("{CLIENTS}-form-%").into()],
        )
        .await,
        0
    );
    let t1 = login(&app, tenant, "rusto2xv").await;
    let t2 = login(&app, tenant, "rusto2xv").await;
    let t3 = login(&app, tenant, "rusto2xv").await;
    ok(&admin
        .delete_form(
            &app,
            &token_uri("delete"),
            &format!("accessToken={}&marker={marker}", t1.token),
        )
        .await);
    ok(&admin
        .delete_form(
            &app,
            &token_uri("delete-list"),
            &format!("accessTokens={},{}&marker={marker}", t2.token, t3.token),
        )
        .await);
    for session in [&t1, &t2, &t3] {
        assert_eq!(
            session
                .get(&app, "/admin-api/system/auth/get-permission-info")
                .await["code"],
            401
        );
    }
    ok(&plain
        .get(&app, "/admin-api/system/auth/get-permission-info")
        .await);
    // 表单字段进访问日志，凭据字段在入口删掉
    for params in logged_params(&app.db, &marker, 2).await {
        for token in [&t1.token, &t2.token, &t3.token] {
            assert!(!params.contains(token.as_str()), "{params}");
        }
    }

    // 会员令牌（合成：把一个令牌行改成会员类型）：202 日志的用户类型取令牌，用户名为列默认空串
    let member = login(&app, tenant, "rusto2xm").await;
    execute(
        &app.db,
        "UPDATE system_oauth2_access_token SET user_type = 1, user_id = ? WHERE access_token = ?",
        vec![MEMBER.into(), member.token.clone().into()],
    )
    .await;
    ok(&admin
        .delete(
            &app,
            &token_uri(&format!("delete?accessToken={}", member.token)),
        )
        .await);
    let logs = query(
        &app.db,
        "SELECT user_type, username, creator, updater FROM system_login_log WHERE tenant_id = ? AND user_id = ? AND log_type = 202",
        vec![tenant.into(), MEMBER.into()],
    )
    .await;
    assert_eq!(logs.len(), 1);
    assert_eq!(common::get_int(&logs[0], "user_type"), Some(1));
    assert_eq!(
        logs[0].try_get::<Option<String>>("", "username").unwrap(),
        Some(String::new())
    );
    for column in ["creator", "updater"] {
        assert_eq!(
            logs[0].try_get::<Option<String>>("", column).unwrap(),
            Some(admin_id.to_string())
        );
    }

    // 自己登出：200 日志与访问令牌行的创建人、删除人是本人
    let own = login(&app, tenant, "rusto2xv").await;
    ok(&app
        .send(
            Method::POST,
            "/admin-api/system/auth/logout",
            &own.headers(),
            None,
        )
        .await);
    let logs = query(
        &app.db,
        "SELECT user_type, creator, updater FROM system_login_log WHERE tenant_id = ? AND user_id = ? AND log_type = 200",
        vec![tenant.into(), victim.into()],
    )
    .await;
    assert_eq!(logs.len(), 1);
    assert_eq!(common::get_int(&logs[0], "user_type"), Some(2));
    for column in ["creator", "updater"] {
        assert_eq!(
            logs[0].try_get::<Option<String>>("", column).unwrap(),
            Some(victim.to_string())
        );
    }
    assert_eq!(
        scalar(
            &app.db,
            "SELECT updater FROM system_oauth2_access_token WHERE access_token = ?",
            vec![own.token.clone().into()]
        )
        .await,
        Some(victim.to_string())
    );

    // 认证层提前拒绝（无效令牌）的请求：查询串里的凭据照样脱敏，表单未被读取、不进日志
    let rejected = format!("{marker}-401");
    let tenant_header = tenant.to_string();
    let response = app
        .call(form_request(
            &token_uri(&format!(
                "delete-list?accessTokens={PLACEHOLDER}-query&marker={rejected}"
            )),
            &[
                ("tenant-id", tenant_header.as_str()),
                ("Authorization", "Bearer fixture-invalid-placeholder"),
            ],
            &format!("accessTokens={PLACEHOLDER}-form&marker={rejected}"),
        ))
        .await;
    assert_eq!(response["code"], 401, "{response}");
    for params in logged_params(&app.db, &rejected, 1).await {
        assert!(!params.contains(PLACEHOLDER), "{params}");
    }

    execute(
        &app.db,
        "DELETE FROM infra_api_access_log WHERE request_params LIKE ?",
        vec![format!("%{marker}%").into()],
    )
    .await;
    cleanup_clients(&app.db, CLIENTS).await;
    fixture.cleanup(&app.db).await;
}
