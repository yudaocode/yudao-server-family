//! 社交客户端、授权地址、社交登录、绑定与解绑的真实 MySQL + Redis 集成测试。
//!
//! 钉钉（新版）、企业微信、微信公众号、微信小程序的服务端接口用本文件里的本地 HTTP 服务代替
//! （`SystemConfig::social_api_base_override`，路径、查询串与 `Host` 头不变）。本地服务校验凭据、授权码与令牌，
//! 不匹配时按各平台的错误格式返回。真实平台账号未参与。

mod common;

use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::State;
use axum::http::{HeaderMap, Method, StatusCode, Uri};
use axum::response::IntoResponse;
use common::{Fixture, TestApp, execute, query};
use serde_json::{Value as Json, json};

const DING_ID: &str = "dingrustit";
const DING_SECRET: &str = "ding-secret";
const WECOM_CORP: &str = "wwrustit";
const WECOM_SECRET: &str = "wecom-secret";
const WECOM_AGENT: &str = "1000004";
const MP_APPID: &str = "wxmprustit";
const MP_SECRET: &str = "mp-secret";
const MINI_APPID: &str = "wxminirustit";
const MINI_SECRET: &str = "mini-secret";

// ========== 本地平台服务 ==========

#[derive(Debug, Clone)]
struct Captured {
    host: String,
    method: String,
    path: String,
    query: String,
    body: String,
}

#[derive(Clone, Default)]
struct MockState {
    captured: Arc<Mutex<Vec<Captured>>>,
}

impl MockState {
    fn count(&self, path: &str) -> usize {
        self.captured
            .lock()
            .unwrap()
            .iter()
            .filter(|captured| captured.path == path)
            .count()
    }

    fn last(&self, path: &str) -> Captured {
        self.captured
            .lock()
            .unwrap()
            .iter()
            .rev()
            .find(|captured| captured.path == path)
            .cloned()
            .unwrap_or_else(|| panic!("没有请求 {path}"))
    }
}

fn query_map(query: &str) -> HashMap<String, String> {
    form_urlencoded::parse(query.as_bytes())
        .into_owned()
        .collect()
}

/// 授权码形如 `ding-ok-{who}-{n}`：同一个 `who` 是同一个平台用户。
fn who(code: &str, prefix: &str) -> Option<String> {
    let rest = code.strip_prefix(prefix)?;
    Some(rest.split('-').next().unwrap_or_default().to_string())
}

async fn mock_handler(
    State(state): State<MockState>,
    method: Method,
    uri: Uri,
    headers: HeaderMap,
    body: String,
) -> axum::response::Response {
    let captured = Captured {
        host: headers
            .get("host")
            .and_then(|value| value.to_str().ok())
            .unwrap_or_default()
            .to_string(),
        method: method.to_string(),
        path: uri.path().to_string(),
        query: uri.query().unwrap_or_default().to_string(),
        body: body.clone(),
    };
    state.captured.lock().unwrap().push(captured.clone());
    let params = query_map(&captured.query);
    let param = |name: &str| params.get(name).cloned().unwrap_or_default();
    let (status, response) = match (captured.host.as_str(), captured.path.as_str()) {
        ("api.dingtalk.com", "/v1.0/oauth2/userAccessToken") => {
            let request: Json = serde_json::from_str(&body).unwrap_or_default();
            let code = request["code"].as_str().unwrap_or_default();
            if request["clientId"] != DING_ID
                || request["clientSecret"] != DING_SECRET
                || request["grantType"] != "authorization_code"
            {
                (
                    StatusCode::BAD_REQUEST,
                    json!({"code": "invalidClientId", "message": "应用凭证不正确, requestid: r1"}),
                )
            } else if code == "ding-bad" {
                (
                    StatusCode::BAD_REQUEST,
                    json!({"code": "InvalidAuthentication", "message": "无效的临时授权码, requestid: r2", "requestid": "r2"}),
                )
            } else {
                (
                    StatusCode::OK,
                    json!({"accessToken": format!("dt-{code}"), "refreshToken": "dt-refresh", "expireIn": 7200, "corpId": "ding-corp"}),
                )
            }
        }
        ("api.dingtalk.com", "/v1.0/contact/users/me") => {
            let token = headers
                .get("x-acs-dingtalk-access-token")
                .and_then(|value| value.to_str().ok())
                .unwrap_or_default();
            let code = token.strip_prefix("dt-").unwrap_or_default();
            match who(code, "ding-ok-") {
                Some(name) if name == "nounion" => (
                    StatusCode::FORBIDDEN,
                    json!({"code": "Forbidden.AccessDenied.AccessTokenPermissionDenied", "message": "没有调用该接口的权限"}),
                ),
                Some(name) => {
                    let nick = if name == "long" {
                        "长".repeat(40)
                    } else {
                        format!("钉钉{name}")
                    };
                    (
                        StatusCode::OK,
                        json!({"nick": nick, "unionId": format!("union-{name}"), "openId": format!("open-{name}"), "avatarUrl": format!("https://ding/{name}.png"), "mobile": "13900000000"}),
                    )
                }
                None => (
                    StatusCode::UNAUTHORIZED,
                    json!({"code": "InvalidAuthentication", "message": "不合法的access_token"}),
                ),
            }
        }
        ("qyapi.weixin.qq.com", "/cgi-bin/gettoken") => {
            if param("corpid") == WECOM_CORP && param("corpsecret") == WECOM_SECRET {
                (
                    StatusCode::OK,
                    json!({"errcode": 0, "errmsg": "ok", "access_token": "wc-token", "expires_in": 7200}),
                )
            } else {
                (
                    StatusCode::OK,
                    json!({"errcode": 40001, "errmsg": "invalid credential, hint: [abc], from ip: 1.2.3.4, more info at https://open.work.weixin.qq.com/devtool/query?e=40001"}),
                )
            }
        }
        ("qyapi.weixin.qq.com", "/cgi-bin/user/getuserinfo") => {
            if param("access_token") != "wc-token" {
                (
                    StatusCode::OK,
                    json!({"errcode": 40014, "errmsg": "invalid access_token"}),
                )
            } else if param("code") == "wc-nouser" {
                (
                    StatusCode::OK,
                    json!({"errcode": 0, "errmsg": "ok", "OpenId": "outsider"}),
                )
            } else {
                (
                    StatusCode::OK,
                    json!({"errcode": 0, "errmsg": "ok", "UserId": "zhangsan", "user_ticket": "wc-ticket"}),
                )
            }
        }
        ("qyapi.weixin.qq.com", "/cgi-bin/user/get") => {
            if param("access_token") == "wc-token" && param("userid") == "zhangsan" {
                (
                    StatusCode::OK,
                    json!({"errcode": 0, "errmsg": "ok", "userid": "zhangsan", "name": "张三", "alias": "三哥", "avatar": "https://wecom/a.png"}),
                )
            } else {
                (
                    StatusCode::OK,
                    json!({"errcode": 60111, "errmsg": "userid not found"}),
                )
            }
        }
        ("qyapi.weixin.qq.com", "/cgi-bin/auth/getuserdetail") => {
            let request: Json = serde_json::from_str(&body).unwrap_or_default();
            if param("access_token") == "wc-token" && request["user_ticket"] == "wc-ticket" {
                (
                    StatusCode::OK,
                    json!({"errcode": 0, "errmsg": "ok", "userid": "zhangsan", "mobile": "13900000001", "avatar": "https://wecom/b.png"}),
                )
            } else {
                (
                    StatusCode::OK,
                    json!({"errcode": 40129, "errmsg": "invalid user_ticket"}),
                )
            }
        }
        ("api.weixin.qq.com", "/sns/oauth2/access_token") => {
            let code = param("code");
            if param("appid") != MP_APPID
                || param("secret") != MP_SECRET
                || param("grant_type") != "authorization_code"
            {
                (
                    StatusCode::OK,
                    json!({"errcode": 40125, "errmsg": "invalid appsecret, rid: x"}),
                )
            } else if code == "mp-bad" {
                (
                    StatusCode::OK,
                    json!({"errcode": 40029, "errmsg": "invalid code, rid: 6123"}),
                )
            } else {
                let scope = if code == "mp-base" {
                    "snsapi_base"
                } else {
                    "snsapi_userinfo"
                };
                (
                    StatusCode::OK,
                    json!({"access_token": "mp-at", "expires_in": 7200, "refresh_token": "mp-rt", "openid": format!("mp-open-{code}"), "scope": scope, "is_snapshotuser": 0}),
                )
            }
        }
        ("api.weixin.qq.com", "/sns/userinfo") => {
            if param("access_token") == "mp-at" && param("lang") == "zh_CN" {
                (
                    StatusCode::OK,
                    json!({"openid": param("openid"), "nickname": "公众号用户", "headimgurl": "https://mp/1.png", "unionid": "mp-union"}),
                )
            } else {
                (
                    StatusCode::OK,
                    json!({"errcode": 40001, "errmsg": "invalid credential"}),
                )
            }
        }
        ("api.weixin.qq.com", "/sns/jscode2session") => {
            if param("appid") != MINI_APPID || param("secret") != MINI_SECRET {
                (
                    StatusCode::OK,
                    json!({"errcode": 40013, "errmsg": "invalid appid"}),
                )
            } else if param("js_code") == "mini-bad" {
                (
                    StatusCode::OK,
                    json!({"errcode": 40163, "errmsg": "code been used, rid: y"}),
                )
            } else {
                (
                    StatusCode::OK,
                    json!({"openid": "mini-open", "session_key": "mini-session", "unionid": "mini-union"}),
                )
            }
        }
        (host, path) => (
            StatusCode::NOT_FOUND,
            json!({"error": format!("unexpected {host}{path}")}),
        ),
    };
    (status, axum::Json(response)).into_response()
}

async fn start_mock(state: MockState) -> SocketAddr {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let router = axum::Router::new().fallback(mock_handler).with_state(state);
    tokio::spawn(async move {
        axum::serve(listener, router).await.unwrap();
    });
    addr
}

// ========== 管理端调用 ==========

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

async fn session(app: &TestApp, tenant: &str, username: &str) -> Session {
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant)],
            &json!({"username": username, "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    Session {
        tenant: tenant.to_string(),
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    }
}

fn client_body(name: &str, social_type: i32, client_id: &str, secret: &str) -> Json {
    json!({
        "name": name,
        "socialType": social_type,
        "userType": 2,
        "clientId": client_id,
        "clientSecret": secret,
        "status": 0
    })
}

async fn create_client(app: &TestApp, admin: &Session, body: &Json) -> i64 {
    let response = app
        .post_json(
            "/admin-api/system/social-client/create",
            &admin.headers(),
            body,
        )
        .await;
    assert_eq!(response["code"], 0, "{response}");
    long(&response["data"])
}

/// `JsonLong` 的值（数字或字符串）。
fn long(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|text| text.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号: {value}"))
}

/// 取授权地址并解析出 state。
async fn authorize(app: &TestApp, tenant: &str, social_type: i32, redirect_uri: &str) -> Json {
    app.get(
        &format!(
            "/admin-api/system/auth/social-auth-redirect?type={social_type}&redirectUri={}",
            common::encode(redirect_uri)
        ),
        &[("tenant-id", tenant)],
    )
    .await
}

fn state_of(url: &str) -> String {
    let query = url.split_once('?').unwrap().1;
    let query = query.split('#').next().unwrap();
    query
        .split('&')
        .find_map(|pair| pair.strip_prefix("state="))
        .unwrap()
        .to_string()
}

async fn new_state(app: &TestApp, tenant: &str, social_type: i32) -> String {
    let body = authorize(app, tenant, social_type, "http://127.0.0.1/social-login").await;
    assert_eq!(body["code"], 0, "{body}");
    state_of(body["data"].as_str().unwrap())
}

async fn social_login(
    app: &TestApp,
    tenant: &str,
    social_type: i32,
    code: &str,
    state: &str,
) -> Json {
    app.post_json(
        "/admin-api/system/auth/social-login",
        &[("tenant-id", tenant)],
        &json!({"type": social_type, "code": code, "state": state}),
    )
    .await
}

async fn bind(app: &TestApp, session: &Session, social_type: i32, code: &str, state: &str) -> Json {
    app.post_json(
        "/admin-api/system/social-user/bind",
        &session.headers(),
        &json!({"type": social_type, "code": code, "state": state}),
    )
    .await
}

async fn bind_list(app: &TestApp, session: &Session) -> Vec<Json> {
    let body = app
        .get(
            "/admin-api/system/social-user/get-bind-list",
            &session.headers(),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    body["data"].as_array().unwrap().clone()
}

/// 社交用户的一行（按类型与 openid）。
async fn social_user_row(
    app: &TestApp,
    tenant_id: i64,
    social_type: i32,
    openid: &str,
) -> HashMap<String, Json> {
    let rows = query(
        &app.db,
        "SELECT CAST(id AS SIGNED) AS id, nickname, avatar, token, raw_token_info, raw_user_info, code, state, creator \
         FROM system_social_user WHERE tenant_id = ? AND type = ? AND openid = ? AND deleted = 0",
        vec![tenant_id.into(), social_type.into(), openid.into()],
    )
    .await;
    assert_eq!(rows.len(), 1, "{openid}");
    let row = &rows[0];
    let mut map = HashMap::new();
    map.insert(
        "id".to_string(),
        json!(row.try_get::<i64>("", "id").unwrap()),
    );
    for column in ["nickname", "raw_token_info", "raw_user_info", "code"] {
        map.insert(
            column.to_string(),
            json!(row.try_get::<String>("", column).unwrap()),
        );
    }
    for column in ["avatar", "token", "state", "creator"] {
        map.insert(
            column.to_string(),
            json!(row.try_get::<Option<String>>("", column).unwrap()),
        );
    }
    map
}

/// 有效绑定：`(user_id, social_type, social_user_id)`。
async fn binds(app: &TestApp, tenant_id: i64) -> Vec<(i64, i32, i64)> {
    query(
        &app.db,
        "SELECT user_id, social_type, social_user_id FROM system_social_user_bind \
         WHERE tenant_id = ? AND user_type = 2 AND deleted = 0 ORDER BY id",
        vec![tenant_id.into()],
    )
    .await
    .iter()
    .map(|row| {
        (
            row.try_get("", "user_id").unwrap(),
            row.try_get::<i32>("", "social_type").unwrap(),
            row.try_get("", "social_user_id").unwrap(),
        )
    })
    .collect()
}

async fn login_logs(app: &TestApp, tenant_id: i64, log_type: i32) -> Vec<(String, i32)> {
    query(
        &app.db,
        "SELECT username, result FROM system_login_log WHERE tenant_id = ? AND log_type = ? ORDER BY id",
        vec![tenant_id.into(), log_type.into()],
    )
    .await
    .iter()
    .map(|row| {
        (
            row.try_get("", "username").unwrap(),
            row.try_get::<i32>("", "result").unwrap(),
        )
    })
    .collect()
}

/// 访问日志异步写入：轮询到至少 `count` 条，返回 `request_params`。
async fn access_params(app: &TestApp, tenant_id: i64, url: &str, count: usize) -> Vec<String> {
    for _ in 0..100 {
        let rows = query(
            &app.db,
            "SELECT request_params FROM infra_api_access_log WHERE tenant_id = ? AND request_url = ? ORDER BY id",
            vec![tenant_id.into(), url.into()],
        )
        .await;
        if rows.len() >= count {
            return rows
                .iter()
                .map(|row| row.try_get("", "request_params").unwrap())
                .collect();
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("{url} 的访问日志 5 秒内不足 {count} 条");
}

async fn redis_ttl(app: &TestApp, key: &str) -> i64 {
    let mut redis = app.redis.clone();
    redis::cmd("TTL")
        .arg(key)
        .query_async::<i64>(&mut redis)
        .await
        .unwrap()
}

fn auth_failure(body: &Json, reason: &str) {
    assert_eq!(body["code"], 1_002_018_000, "{body}");
    assert_eq!(
        body["msg"],
        format!("社交授权失败，原因是：{reason}"),
        "{body}"
    );
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL 与 YUDAO_TEST_REDIS_URL"]
async fn social_client_authorize_login_bind_unbind() {
    let state = MockState::default();
    let mock = start_mock(state.clone()).await;
    let mut app = TestApp::new().await;
    app.config.social_api_base_override = Some(format!("http://{mock}"));
    let fixture = Fixture::new("social");
    fixture.cleanup(&app.db).await;
    let tenant_id = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant = tenant_id.to_string();
    let other_tenant_id = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let other_tenant = other_tenant_id.to_string();
    let admin_id = fixture
        .user(&app.db, tenant_id, "rustsocadm", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant_id, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant_id, admin_id, role).await;
    let plain_id = fixture
        .user(&app.db, tenant_id, "rustsocplain", "pass1234", 0)
        .await;
    let off_id = fixture
        .user(&app.db, tenant_id, "rustsocoff", "pass1234", 0)
        .await;
    let admin = session(&app, &tenant, "rustsocadm").await;
    let plain = session(&app, &tenant, "rustsocplain").await;
    let off = session(&app, &tenant, "rustsocoff").await;

    // ===== 社交客户端：校验、权限、创建、唯一、读取、分页、修改、删除 =====
    let mut bad = client_body("钉钉", 20, DING_ID, DING_SECRET);
    bad["name"] = Json::Null;
    let body = app
        .post_json(
            "/admin-api/system/social-client/create",
            &admin.headers(),
            &bad,
        )
        .await;
    assert_eq!(body["msg"], "请求参数不正确:应用名不能为空", "{body}");
    let body = app
        .post_json(
            "/admin-api/system/social-client/create",
            &admin.headers(),
            &client_body("企微", 30, WECOM_CORP, WECOM_SECRET),
        )
        .await;
    assert_eq!(body["msg"], "请求参数不正确:agentId 不能为空", "{body}");
    let mut bad = client_body("x", 99, "a", "b");
    bad["userType"] = json!(3);
    let body = app
        .post_json(
            "/admin-api/system/social-client/create",
            &admin.headers(),
            &bad,
        )
        .await;
    assert_eq!(body["code"], 400, "{body}");
    let body = app
        .post_json(
            "/admin-api/system/social-client/create",
            &plain.headers(),
            &client_body("钉钉", 20, DING_ID, DING_SECRET),
        )
        .await;
    assert_eq!(body["code"], 403, "{body}");

    let ding_client =
        create_client(&app, &admin, &client_body("钉钉", 20, DING_ID, DING_SECRET)).await;
    let body = app
        .post_json(
            "/admin-api/system/social-client/create",
            &admin.headers(),
            &client_body("钉钉 2", 20, "other", "other"),
        )
        .await;
    assert_eq!(body["code"], 1_002_018_211, "{body}");
    let mut wecom = client_body("企业微信", 30, WECOM_CORP, WECOM_SECRET);
    wecom["agentId"] = json!(WECOM_AGENT);
    let wecom_client = create_client(&app, &admin, &wecom).await;
    create_client(
        &app,
        &admin,
        &client_body("公众号", 31, MP_APPID, MP_SECRET),
    )
    .await;
    create_client(
        &app,
        &admin,
        &client_body("小程序", 34, MINI_APPID, MINI_SECRET),
    )
    .await;
    create_client(
        &app,
        &admin,
        &client_body("Gitee", 10, "gitee&id", "gitee-secret"),
    )
    .await;
    let mut alipay = client_body("支付宝", 40, "alipay", "alipay-secret");
    alipay["publicKey"] = json!("pk");
    create_client(&app, &admin, &alipay).await;
    let mut qq = client_body("QQ", 50, "qq", "qq-secret");
    qq["status"] = json!(1);
    create_client(&app, &admin, &qq).await;
    // 同一平台的会员端应用与管理端互不冲突
    let mut member = client_body("钉钉会员", 20, "m", "m");
    member["userType"] = json!(1);
    let member_client = create_client(&app, &admin, &member).await;

    let body = app
        .get(
            &format!("/admin-api/system/social-client/get?id={wecom_client}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(body["data"]["agentId"], WECOM_AGENT, "{body}");
    assert_eq!(body["data"]["clientSecret"], WECOM_SECRET, "{body}");
    assert_eq!(body["data"]["socialType"], 30, "{body}");
    let body = app
        .get(
            "/admin-api/system/social-client/page?pageNo=1&pageSize=10&name=%E9%92%89%E9%92%89&userType=2",
            &admin.headers(),
        )
        .await;
    assert_eq!(body["data"]["total"], 1, "{body}");
    assert_eq!(long(&body["data"]["list"][0]["id"]), ding_client, "{body}");
    // 其它租户看不到
    let body = app
        .get(
            &format!("/admin-api/system/social-client/get?id={ding_client}"),
            &[
                ("tenant-id", other_tenant.as_str()),
                ("Authorization", admin.auth.as_str()),
            ],
        )
        .await;
    assert_ne!(body["code"], 0, "跨租户令牌应被拒绝: {body}");

    let mut update = member.clone();
    update["id"] = json!(member_client);
    update["socialType"] = json!(20);
    update["userType"] = json!(2);
    let body = app
        .send(
            Method::PUT,
            "/admin-api/system/social-client/update",
            &admin.headers(),
            Some(&update),
        )
        .await;
    assert_eq!(body["code"], 1_002_018_211, "{body}");
    update["id"] = json!(999_999_999);
    let body = app
        .send(
            Method::PUT,
            "/admin-api/system/social-client/update",
            &admin.headers(),
            Some(&update),
        )
        .await;
    assert_eq!(body["code"], 1_002_018_210, "{body}");
    let mut update = member.clone();
    update["id"] = json!(member_client);
    update["name"] = json!("钉钉会员（改）");
    let body = app
        .send(
            Method::PUT,
            "/admin-api/system/social-client/update",
            &admin.headers(),
            Some(&update),
        )
        .await;
    assert_eq!(body["data"], true, "{body}");
    let body = app
        .get(
            &format!("/admin-api/system/social-client/get?id={member_client}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(body["data"]["name"], "钉钉会员（改）", "{body}");
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/social-client/delete-list?ids={member_client}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["data"], true, "{body}");
    let body = app
        .send(
            Method::DELETE,
            &format!("/admin-api/system/social-client/delete?id={member_client}"),
            &admin.headers(),
            None,
        )
        .await;
    assert_eq!(body["code"], 1_002_018_210, "{body}");

    // ===== 授权地址 =====
    let body = authorize(&app, &tenant, 10, "http://127.0.0.1/social-login?x=1").await;
    let url = body["data"].as_str().unwrap().to_string();
    let gitee_state = state_of(&url);
    assert_eq!(gitee_state.len(), 32);
    assert!(gitee_state.chars().all(|c| c.is_ascii_hexdigit()));
    assert_eq!(
        url,
        format!(
            "https://gitee.com/oauth/authorize?response_type=code&client_id=gitee%26id&redirect_uri=http://127.0.0.1/social-login?x=1&state={gitee_state}&scope=user_info"
        )
    );
    let ttl = redis_ttl(&app, &format!("social_auth_state:{gitee_state}")).await;
    assert!((86_000..=86_400).contains(&ttl), "{ttl}");

    let body = authorize(&app, &tenant, 20, "http://127.0.0.1/cb").await;
    let url = body["data"].as_str().unwrap();
    let ding_state = state_of(url);
    assert_eq!(
        url,
        format!(
            "https://login.dingtalk.com/oauth2/challenge.htm?response_type=code&client_id={DING_ID}&scope=openid&redirect_uri=http://127.0.0.1/cb&prompt=consent&org_type=&corpId=&exclusiveLogin=false&exclusiveCorpId=&state={ding_state}"
        )
    );
    let body = authorize(&app, &tenant, 30, "http://127.0.0.1/cb").await;
    let url = body["data"].as_str().unwrap();
    assert_eq!(
        url,
        format!(
            "https://open.work.weixin.qq.com/wwopen/sso/qrConnect?appid={WECOM_CORP}&agentid={WECOM_AGENT}&redirect_uri=http://127.0.0.1/cb&state={}&lang=zh",
            state_of(url)
        )
    );
    let body = authorize(&app, &tenant, 31, "http://127.0.0.1/cb?a=1").await;
    let url = body["data"].as_str().unwrap();
    assert_eq!(
        url,
        format!(
            "https://open.weixin.qq.com/connect/oauth2/authorize?appid={MP_APPID}&redirect_uri=http%3A%2F%2F127.0.0.1%2Fcb%3Fa%3D1&response_type=code&scope=snsapi_userinfo&state={}#wechat_redirect",
            state_of(url)
        )
    );
    auth_failure(
        &authorize(&app, &tenant, 50, "http://127.0.0.1/cb").await,
        "社交平台未配置",
    );
    auth_failure(
        &authorize(&app, &tenant, 60, "http://127.0.0.1/cb").await,
        "社交平台未配置",
    );
    auth_failure(
        &authorize(&app, &tenant, 99, "http://127.0.0.1/cb").await,
        "社交平台未开启",
    );
    auth_failure(
        &authorize(&app, &tenant, 40, "http://127.0.0.1/cb").await,
        "暂不支持支付宝小程序授权",
    );
    auth_failure(
        &authorize(&app, &tenant, 10, "ftp://127.0.0.1/cb").await,
        "Illegal redirect uri [GITEE]",
    );
    let body = authorize(&app, &tenant, 34, "http://127.0.0.1/cb").await;
    assert_eq!(body["code"], 500, "{body}");
    let body = app
        .get(
            "/admin-api/system/auth/social-auth-redirect?type=20",
            &[("tenant-id", tenant.as_str())],
        )
        .await;
    assert_eq!(body["code"], 400, "{body}");
    // 其它租户没有配置
    auth_failure(
        &authorize(&app, &other_tenant, 20, "http://127.0.0.1/cb").await,
        "社交平台未配置",
    );

    // ===== 社交登录：state 校验、未绑定、复用授权码 =====
    let body = social_login(&app, &tenant, 20, "ding-ok-a-1", "not-cached").await;
    auth_failure(&body, "Illegal state [DINGTALK_V2]");
    assert_eq!(state.count("/v1.0/oauth2/userAccessToken"), 0);
    let body = social_login(&app, &tenant, 20, "", &ding_state).await;
    assert_eq!(body["msg"], "请求参数不正确:授权码不能为空", "{body}");
    // Gitee 没有忽略回调地址：登录时回调地址为空，构造请求失败（与 Java 一致）
    auth_failure(
        &social_login(&app, &tenant, 10, "gitee-code", &gitee_state).await,
        "Illegal redirect uri [GITEE]",
    );

    let body = social_login(&app, &tenant, 20, "ding-ok-a-1", &ding_state).await;
    assert_eq!(body["code"], 1_002_000_005, "{body}");
    let token_request = state.last("/v1.0/oauth2/userAccessToken");
    assert_eq!(token_request.method, "POST");
    let token_body: Json = serde_json::from_str(&token_request.body).unwrap();
    assert_eq!(
        token_body,
        json!({"grantType": "authorization_code", "clientId": DING_ID, "clientSecret": DING_SECRET, "code": "ding-ok-a-1"})
    );
    let row = social_user_row(&app, tenant_id, 20, "union-a").await;
    assert_eq!(row["nickname"], "钉钉a");
    assert_eq!(row["avatar"], "https://ding/a.png");
    assert_eq!(row["token"], "dt-ding-ok-a-1");
    assert_eq!(row["code"], "ding-ok-a-1");
    assert_eq!(row["state"], ding_state.as_str());
    assert_eq!(row["creator"], "", "未登录时创建者为空串（列默认值）");
    let raw_token: Json = serde_json::from_str(row["raw_token_info"].as_str().unwrap()).unwrap();
    assert_eq!(raw_token["accessToken"], "dt-ding-ok-a-1");
    assert_eq!(raw_token["openId"], "open-a");
    assert_eq!(raw_token["unionId"], "union-a");
    assert_eq!(raw_token["corpId"], "ding-corp");
    assert_eq!(raw_token["expireIn"], 7200);
    assert!(raw_token["uid"].is_null() && raw_token.get("uid").is_some());
    let raw_user: Json = serde_json::from_str(row["raw_user_info"].as_str().unwrap()).unwrap();
    assert_eq!(raw_user["mobile"], "13900000000");
    // 同一 code + state 复用已保存的社交用户，不再请求平台
    let calls = state.count("/v1.0/oauth2/userAccessToken");
    let body = social_login(&app, &tenant, 20, "ding-ok-a-1", &ding_state).await;
    assert_eq!(body["code"], 1_002_000_005, "{body}");
    assert_eq!(state.count("/v1.0/oauth2/userAccessToken"), calls);

    // 平台失败：令牌接口报错、用户接口无权限
    auth_failure(
        &social_login(&app, &tenant, 20, "ding-bad", &ding_state).await,
        "InvalidAuthentication: 无效的临时授权码 [DINGTALK_V2]",
    );
    auth_failure(
        &social_login(&app, &tenant, 20, "ding-ok-nounion-1", &ding_state).await,
        "未获取到用户标识",
    );

    // ===== 绑定：已登录用户绑定，再用授权码登录 =====
    let body = bind(&app, &admin, 20, "ding-ok-b-1", &ding_state).await;
    assert_eq!(body["data"], true, "{body}");
    let row_b = social_user_row(&app, tenant_id, 20, "union-b").await;
    assert_eq!(row_b["creator"], admin_id.to_string());
    let list = bind_list(&app, &admin).await;
    assert_eq!(list.len(), 1);
    assert_eq!(list[0]["openid"], "union-b");
    assert_eq!(list[0]["type"], 20);
    assert_eq!(list[0]["nickname"], "钉钉b");
    assert!(list[0]["token"].is_null() && list[0]["rawUserInfo"].is_null());
    let body = social_login(&app, &tenant, 20, "ding-ok-b-2", &ding_state).await;
    assert_eq!(body["code"], 0, "{body}");
    assert!(body["data"]["accessToken"].as_str().is_some());
    // 新授权码按 openid 更新同一个社交用户
    let row_b2 = social_user_row(&app, tenant_id, 20, "union-b").await;
    assert_eq!(row_b2["id"], row_b["id"]);
    assert_eq!(row_b2["code"], "ding-ok-b-2");
    assert_eq!(row_b2["token"], "dt-ding-ok-b-2");
    assert_eq!(
        login_logs(&app, tenant_id, 101).await,
        vec![("rustsocadm".to_string(), 0)]
    );

    // 同一平台再绑定另一个社交用户：替换本用户在该平台的绑定
    bind(&app, &admin, 20, "ding-ok-c-1", &ding_state).await;
    let list = bind_list(&app, &admin).await;
    assert_eq!(list.len(), 1);
    assert_eq!(list[0]["openid"], "union-c");
    // 社交用户 b 改绑给普通用户：之前绑定它的记录（已被替换）不再生效，普通用户可用 b 登录
    bind(&app, &plain, 20, "ding-ok-b-3", &ding_state).await;
    let body = social_login(&app, &tenant, 20, "ding-ok-b-4", &ding_state).await;
    assert_eq!(body["code"], 0, "{body}");
    // 社交用户 c 改绑给待禁用用户：管理员失去绑定
    bind(&app, &off, 20, "ding-ok-c-2", &ding_state).await;
    assert!(bind_list(&app, &admin).await.is_empty());
    execute(
        &app.db,
        "UPDATE system_users SET status = 1 WHERE id = ?",
        vec![off_id.into()],
    )
    .await;
    let body = social_login(&app, &tenant, 20, "ding-ok-c-3", &ding_state).await;
    assert_eq!(body["code"], 1_002_000_001, "{body}");
    assert_eq!(
        login_logs(&app, tenant_id, 101).await,
        vec![
            ("rustsocadm".to_string(), 0),
            ("rustsocplain".to_string(), 0),
            ("rustsocoff".to_string(), 20)
        ]
    );
    // 绑定的用户被删除
    execute(
        &app.db,
        "UPDATE system_users SET deleted = 1 WHERE id = ?",
        vec![off_id.into()],
    )
    .await;
    let body = social_login(&app, &tenant, 20, "ding-ok-c-4", &ding_state).await;
    assert_eq!(body["code"], 1_002_003_003, "{body}");
    let mut active: Vec<(i64, i32)> = binds(&app, tenant_id)
        .await
        .iter()
        .map(|(user, social_type, _)| (*user, *social_type))
        .collect();
    active.sort();
    let mut expected = vec![(plain_id, 20), (off_id, 20)];
    expected.sort();
    assert_eq!(active, expected);

    // ===== 账号密码登录时绑定（企业微信） =====
    let wecom_state = new_state(&app, &tenant, 30).await;
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": "rustsocadm", "password": "pass1234", "socialType": 30, "socialCode": "wc-ok", "socialState": wecom_state}),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let row = social_user_row(&app, tenant_id, 30, "zhangsan").await;
    assert_eq!(row["nickname"], "三哥");
    assert_eq!(row["avatar"], "https://wecom/b.png", "敏感信息覆盖基础信息");
    assert_eq!(row["token"], "wc-token");
    let raw_user: Json = serde_json::from_str(row["raw_user_info"].as_str().unwrap()).unwrap();
    assert_eq!(raw_user["mobile"], "13900000001");
    assert_eq!(raw_user["name"], "张三");
    let raw_token: Json = serde_json::from_str(row["raw_token_info"].as_str().unwrap()).unwrap();
    assert_eq!(raw_token["code"], "wc-ok");
    let detail = state.last("/cgi-bin/auth/getuserdetail");
    assert_eq!(detail.method, "POST");
    assert_eq!(query_map(&detail.query)["access_token"], "wc-token");
    let list = bind_list(&app, &admin).await;
    assert_eq!(list.len(), 1);
    assert_eq!(list[0]["openid"], "zhangsan");
    // state 不对：登录失败，不发令牌
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": "rustsocadm", "password": "pass1234", "socialType": 30, "socialCode": "wc-ok2", "socialState": "bad-state"}),
        )
        .await;
    auth_failure(&body, "Illegal state [WECHAT_ENTERPRISE]");
    auth_failure(
        &bind(&app, &admin, 30, "wc-nouser", &wecom_state).await,
        "Unidentified platform [WECHAT_ENTERPRISE]",
    );
    // 凭据错误：平台文案去掉 hint 与调用方 IP
    let mut wrong = wecom.clone();
    wrong["id"] = json!(wecom_client);
    wrong["clientSecret"] = json!("wrong");
    app.send(
        Method::PUT,
        "/admin-api/system/social-client/update",
        &admin.headers(),
        Some(&wrong),
    )
    .await;
    auth_failure(
        &bind(&app, &admin, 30, "wc-ok3", &wecom_state).await,
        "invalid credential [WECHAT_ENTERPRISE]",
    );
    // 停用后不可用
    wrong["clientSecret"] = json!(WECOM_SECRET);
    wrong["status"] = json!(1);
    app.send(
        Method::PUT,
        "/admin-api/system/social-client/update",
        &admin.headers(),
        Some(&wrong),
    )
    .await;
    auth_failure(
        &bind(&app, &admin, 30, "wc-ok4", &wecom_state).await,
        "社交平台未配置",
    );

    // ===== 微信公众号 =====
    let mp_state = new_state(&app, &tenant, 31).await;
    assert_eq!(
        bind(&app, &plain, 31, "mp-ok", &mp_state).await["data"],
        true
    );
    let row = social_user_row(&app, tenant_id, 31, "mp-open-mp-ok").await;
    assert_eq!(row["nickname"], "公众号用户");
    assert_eq!(row["avatar"], "https://mp/1.png");
    let raw_token: Json = serde_json::from_str(row["raw_token_info"].as_str().unwrap()).unwrap();
    assert_eq!(raw_token["unionId"], "mp-union");
    assert_eq!(raw_token["scope"], "snsapi_userinfo");
    assert_eq!(raw_token["snapshotUser"], false);
    let userinfo_calls = state.count("/sns/userinfo");
    assert_eq!(
        bind(&app, &plain, 31, "mp-base", &mp_state).await["data"],
        true
    );
    assert_eq!(
        state.count("/sns/userinfo"),
        userinfo_calls,
        "snsapi_base 不取用户信息"
    );
    let row = social_user_row(&app, tenant_id, 31, "mp-open-mp-base").await;
    assert_eq!(row["nickname"], "");
    assert_eq!(row["avatar"], Json::Null);
    // 原始用户数据为令牌（fastjson：不含 null，键按字母序）
    assert_eq!(
        row["raw_user_info"],
        r#"{"accessToken":"mp-at","expireIn":7200,"openId":"mp-open-mp-base","refreshToken":"mp-rt","refreshTokenExpireIn":0,"scope":"snsapi_base","snapshotUser":false}"#
    );
    let body = bind(&app, &plain, 31, "mp-bad", &mp_state).await;
    auth_failure(&body, "invalid code");

    // ===== 微信小程序：不校验 state =====
    assert_eq!(
        bind(&app, &plain, 34, "mini-ok", "any-state").await["data"],
        true
    );
    let row = social_user_row(&app, tenant_id, 34, "mini-open").await;
    assert_eq!(row["raw_user_info"], "null");
    assert_eq!(row["token"], "mini-session");
    assert_eq!(row["nickname"], "");
    assert_eq!(row["avatar"], "");
    auth_failure(
        &bind(&app, &plain, 34, "mini-bad", "any-state").await,
        "code been used",
    );
    let request = state.last("/sns/jscode2session");
    assert_eq!(query_map(&request.query)["js_code"], "mini-bad");

    // ===== 超长昵称按列宽截断 =====
    bind(&app, &plain, 20, "ding-ok-long-1", &ding_state).await;
    let row = social_user_row(&app, tenant_id, 20, "union-long").await;
    assert_eq!(row["nickname"], "长".repeat(32));

    // ===== 解绑 =====
    let body = app
        .send(
            Method::DELETE,
            "/admin-api/system/social-user/unbind",
            &plain.headers(),
            Some(&json!({"type": 31, "openid": "mp-open-mp-base"})),
        )
        .await;
    assert_eq!(body["data"], true, "{body}");
    let openids: Vec<String> = bind_list(&app, &plain)
        .await
        .iter()
        .map(|item| item["openid"].as_str().unwrap().to_string())
        .collect();
    assert!(
        !openids.iter().any(|openid| openid.starts_with("mp-open")),
        "{openids:?}"
    );
    let body = app
        .send(
            Method::DELETE,
            "/admin-api/system/social-user/unbind",
            &plain.headers(),
            Some(&json!({})),
        )
        .await;
    assert_eq!(body["code"], 1_002_018_001, "{body}");

    // ===== 社交用户查询（需要权限） =====
    let body = app
        .get(
            "/admin-api/system/social-user/page?pageNo=1&pageSize=50&type=20",
            &admin.headers(),
        )
        .await;
    let openids: Vec<&str> = body["data"]["list"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| item["openid"].as_str().unwrap())
        .collect();
    assert_eq!(
        openids,
        ["union-long", "union-c", "union-b", "union-a"],
        "{body}"
    );
    let id = row_b["id"].as_i64().unwrap();
    let body = app
        .get(
            &format!("/admin-api/system/social-user/get?id={id}"),
            &admin.headers(),
        )
        .await;
    assert_eq!(long(&body["data"]["id"]), id, "{body}");
    assert_eq!(body["data"]["token"], "dt-ding-ok-b-4", "{body}");
    assert!(body["data"]["createTime"].is_number(), "{body}");
    let body = app
        .get(
            &format!("/admin-api/system/social-user/get?id={id}"),
            &plain.headers(),
        )
        .await;
    assert_eq!(body["code"], 403, "{body}");

    // ===== 访问日志不记授权码 =====
    for params in access_params(&app, tenant_id, "/admin-api/system/social-user/bind", 5).await {
        assert!(
            !params.contains("ding-ok") && !params.contains("mp-ok"),
            "{params}"
        );
    }
    for params in access_params(&app, tenant_id, "/admin-api/system/auth/social-login", 5).await {
        assert!(!params.contains("ding-ok"), "{params}");
    }

    fixture.cleanup(&app.db).await;
}

/// 平台不可达：返回本地文案，不带请求地址、密钥与授权码。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL 与 YUDAO_TEST_REDIS_URL"]
async fn social_platform_unreachable() {
    let closed = {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        listener.local_addr().unwrap()
    };
    let mut app = TestApp::new().await;
    app.config.social_api_base_override = Some(format!("http://{closed}"));
    let fixture = Fixture::new("socdown");
    fixture.cleanup(&app.db).await;
    let tenant_id = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant = tenant_id.to_string();
    let admin_id = fixture
        .user(&app.db, tenant_id, "rustsocdown", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant_id, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant_id, admin_id, role).await;
    let admin = session(&app, &tenant, "rustsocdown").await;
    create_client(
        &app,
        &admin,
        &client_body("小程序", 34, MINI_APPID, MINI_SECRET),
    )
    .await;
    let body = bind(&app, &admin, 34, "mini-secret-code", "s").await;
    auth_failure(&body, "请求社交平台失败 [WECHAT_MINI_PROGRAM]");
    let text = body.to_string();
    assert!(
        !text.contains("127.0.0.1") && !text.contains("mini-secret"),
        "{text}"
    );
    assert!(
        query(
            &app.db,
            "SELECT id FROM system_social_user WHERE tenant_id = ?",
            vec![tenant_id.into()],
        )
        .await
        .is_empty()
    );
    fixture.cleanup(&app.db).await;
}
