//! 注册、扫码登录与 App 地区树：`/admin-api/system/auth/{register,create-qrcode,confirm-qrcode,qrcode-login}`、
//! `/app-api/system/area/tree`，连接真实数据库与 Redis。
//!
//! 断言来源（Java 基线 `9be291b8`）：`AuthController`、`AdminAuthServiceImpl#register/qrcodeLogin`、
//! `AdminUserServiceImpl#registerUser`（`system.user.register-enabled` 必须恰为 `"true"`）、
//! `AdminAuthQrcodeRedisDAO`（`auth_qrcode:{id}:{tenantId}`，180 秒，Hash 的 `status`、`secretHash`、`userId`）、
//! `AuthRegisterReqVO`、`AuthQrcode*ReqVO`、`AppAreaController`、`ErrorCodeConstants`。

mod common;

use std::collections::HashMap;

use redis::AsyncCommands;
use serde_json::{Value as Json, json};
use sha2::{Digest, Sha256};

use common::{Fixture, TestApp, execute, query};

const REGISTER: &str = "/admin-api/system/auth/register";
const CREATE_QRCODE: &str = "/admin-api/system/auth/create-qrcode";
const CONFIRM_QRCODE: &str = "/admin-api/system/auth/confirm-qrcode";
const QRCODE_LOGIN: &str = "/admin-api/system/auth/qrcode-login";
const REGISTER_KEY: &str = "system.user.register-enabled";

/// 注册开关是全局参数：改它的用例与其它注册用例串行。
static REGISTER_SWITCH: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

fn error(code: i64, msg: &str) -> Json {
    json!({"code": code, "msg": msg, "data": null})
}

fn invalid(message: &str) -> Json {
    error(400, &format!("请求参数不正确:{message}"))
}

fn qrcode_invalid() -> Json {
    error(1_002_000_009, "二维码已失效或领取凭证不正确，请重新扫码")
}

async fn post(app: &TestApp, uri: &str, headers: &[(&str, &str)], body: &Json) -> Json {
    app.post_json(uri, headers, body).await
}

async fn create_qrcode(app: &TestApp, tenant: &str) -> Json {
    let body = app
        .send(
            axum::http::Method::POST,
            CREATE_QRCODE,
            &[("tenant-id", tenant)],
            None,
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    body["data"].clone()
}

async fn set_register_value(app: &TestApp, value: Option<&str>) {
    match value {
        Some(value) => {
            execute(
                &app.db,
                "UPDATE infra_config SET value = ?, deleted = 0 WHERE config_key = ?",
                vec![value.into(), REGISTER_KEY.into()],
            )
            .await;
        }
        None => {
            execute(
                &app.db,
                "UPDATE infra_config SET deleted = 1 WHERE config_key = ?",
                vec![REGISTER_KEY.into()],
            )
            .await;
        }
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn register_logs_in_and_enforces_rules() {
    let _serial = REGISTER_SWITCH.lock().await;
    let app = TestApp::new().await;
    let fixture = Fixture::new("register");
    fixture.cleanup(&app.db).await;
    let tenant = fixture
        .tenant(&app.db, "main", 0, "2099-01-01 00:00:00")
        .await;
    let header = tenant.to_string();
    let headers = [("tenant-id", header.as_str())];

    let body = json!({"username": "rustreg01", "nickname": "新同学", "password": "pass1234"});
    let out = post(&app, REGISTER, &headers, &body).await;
    assert_eq!(out["code"], 0, "{out}");
    let data = out["data"].as_object().unwrap();
    let mut keys: Vec<_> = data.keys().cloned().collect();
    keys.sort();
    assert_eq!(
        keys,
        ["accessToken", "expiresTime", "refreshToken", "userId"]
    );
    let user_id = out["data"]["userId"].as_i64().unwrap();

    // 启用的用户、BCrypt 密码、匿名注册没有操作人（creator、updater 写 NULL）
    let rows = query(
        &app.db,
        "SELECT username, nickname, status, password, creator, updater, login_ip FROM system_users WHERE id = ?",
        vec![user_id.into()],
    )
    .await;
    let row = &rows[0];
    assert_eq!(row.try_get::<String>("", "username").unwrap(), "rustreg01");
    assert_eq!(row.try_get::<String>("", "nickname").unwrap(), "新同学");
    assert_eq!(common::get_int(row, "status"), Some(0));
    assert!(
        row.try_get::<String>("", "password")
            .unwrap()
            .starts_with("$2a$")
    );
    for field in ["creator", "updater"] {
        assert_eq!(row.try_get::<Option<String>>("", field).unwrap(), None);
    }
    assert!(
        row.try_get::<Option<String>>("", "login_ip")
            .unwrap()
            .is_some()
    );

    // 登录日志 LOGIN_USERNAME / SUCCESS，注册签发的令牌可用
    let logs = query(
        &app.db,
        "SELECT log_type, result, user_id FROM system_login_log WHERE tenant_id = ? AND username = ?",
        vec![tenant.into(), "rustreg01".into()],
    )
    .await;
    assert_eq!(logs.len(), 1);
    assert_eq!(common::get_int(&logs[0], "log_type"), Some(100));
    assert_eq!(common::get_int(&logs[0], "result"), Some(0));
    assert_eq!(common::get_int(&logs[0], "user_id"), Some(user_id));
    let token = out["data"]["accessToken"].as_str().unwrap();
    let info = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &[
                ("tenant-id", header.as_str()),
                ("Authorization", &format!("Bearer {token}")),
            ],
        )
        .await;
    assert_eq!(info["data"]["user"]["id"], user_id);

    // 账号重复：不再写登录日志
    assert_eq!(
        post(&app, REGISTER, &headers, &body).await,
        error(1_002_003_000, "用户账号已经存在")
    );
    let count = query(
        &app.db,
        "SELECT COUNT(*) AS c FROM system_login_log WHERE tenant_id = ? AND username = ?",
        vec![tenant.into(), "rustreg01".into()],
    )
    .await;
    assert_eq!(common::get_int(&count[0], "c"), Some(1));

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn register_switch_quota_and_validation() {
    let _serial = REGISTER_SWITCH.lock().await;
    let app = TestApp::new().await;
    let fixture = Fixture::new("register-rules");
    fixture.cleanup(&app.db).await;
    let tenant = fixture
        .tenant(&app.db, "main", 0, "2099-01-01 00:00:00")
        .await;
    let header = tenant.to_string();
    let headers = [("tenant-id", header.as_str())];
    let body = json!({"username": "rustreg02", "nickname": "n", "password": "pass1234"});

    // 开关：只有恰为 "true" 才开启（参数全局，用完恢复）
    for value in [Some("false"), Some("TRUE"), Some(""), None] {
        set_register_value(&app, value).await;
        let out = post(&app, REGISTER, &headers, &body).await;
        set_register_value(&app, Some("true")).await;
        assert_eq!(out, error(1_002_003_011, "注册功能已关闭"), "{value:?}");
    }

    // 租户账号额度
    execute(
        &app.db,
        "UPDATE system_tenant SET account_count = 1 WHERE id = ?",
        vec![tenant.into()],
    )
    .await;
    fixture
        .user(&app.db, tenant, "rustquota1", "pass1234", 0)
        .await;
    assert_eq!(
        post(&app, REGISTER, &headers, &body).await,
        error(
            1_002_003_008,
            "创建用户失败，原因：超过租户最大租户配额(1)！"
        )
    );

    // 单字段校验与缺租户
    let cases = [
        (
            json!({"nickname": "n", "password": "pass1234"}),
            "用户账号不能为空",
        ),
        (
            json!({"username": "  ", "nickname": "n", "password": "pass1234"}),
            "用户账号不能为空",
        ),
        (
            json!({"username": "ab", "nickname": "n", "password": "pass1234"}),
            "用户账号长度为 4-30 个字符",
        ),
        (
            json!({"username": "ab_cd", "nickname": "n", "password": "pass1234"}),
            "用户账号由 数字、字母 组成",
        ),
        (
            json!({"username": "abcd", "nickname": " ", "password": "pass1234"}),
            "用户昵称不能为空",
        ),
        (
            json!({"username": "abcd", "nickname": "n".repeat(31), "password": "pass1234"}),
            "用户昵称长度不能超过 30 个字符",
        ),
        (json!({"username": "abcd", "nickname": "n"}), "密码不能为空"),
        (
            json!({"username": "abcd", "nickname": "n", "password": "123"}),
            "密码长度为 4-16 位",
        ),
    ];
    for (case, message) in cases {
        assert_eq!(
            post(&app, REGISTER, &headers, &case).await,
            invalid(message),
            "{case}"
        );
    }
    assert_eq!(
        post(&app, REGISTER, &[], &body).await,
        error(400, "请求的租户标识未传递，请进行排查")
    );

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn qrcode_create_confirm_and_claim_once() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("qrcode");
    fixture.cleanup(&app.db).await;
    let tenant = fixture
        .tenant(&app.db, "main", 0, "2099-01-01 00:00:00")
        .await;
    let stranger = fixture
        .tenant(&app.db, "stranger", 0, "2099-01-01 00:00:00")
        .await;
    let user_id = fixture
        .user(&app.db, tenant, "rustqr001", "pass1234", 0)
        .await;
    let other_id = fixture
        .user(&app.db, tenant, "rustqr002", "pass1234", 0)
        .await;
    let header = tenant.to_string();
    let headers = [("tenant-id", header.as_str())];

    let login = |name: &'static str| {
        let app = app.clone();
        let header = header.clone();
        async move {
            let out = app
                .post_json(
                    "/admin-api/system/auth/login",
                    &[("tenant-id", header.as_str())],
                    &json!({"username": name, "password": "pass1234"}),
                )
                .await;
            out["data"]["accessToken"].as_str().unwrap().to_owned()
        }
    };
    let token = login("rustqr001").await;
    let other_token = login("rustqr002").await;
    let bearer = format!("Bearer {token}");
    let other_bearer = format!("Bearer {other_token}");

    let created = create_qrcode(&app, &header).await;
    let qrcode_id = created["qrcodeId"].as_str().unwrap().to_owned();
    let secret = created["secret"].as_str().unwrap().to_owned();
    assert_eq!(qrcode_id.len(), 32);
    assert_eq!(secret.len(), 32);
    assert_ne!(qrcode_id, secret);
    assert_eq!(created["qrContent"], format!("YuDaoLogin:{qrcode_id}"));
    assert_eq!(created["expiresIn"], 180);

    // Redis：键带租户后缀，只存凭证摘要
    let mut redis = app.redis.clone();
    let key = format!("auth_qrcode:{qrcode_id}:{tenant}");
    let stored: HashMap<String, String> = redis.hgetall(&key).await.unwrap();
    let digest = hex::encode(Sha256::digest(secret.as_bytes()));
    assert_eq!(
        stored,
        HashMap::from([
            ("status".to_owned(), "0".to_owned()),
            ("secretHash".to_owned(), digest)
        ])
    );
    let ttl: i64 = redis.ttl(&key).await.unwrap();
    assert!((1..=180).contains(&ttl), "{ttl}");
    let plain: HashMap<String, String> = redis
        .hgetall(format!("auth_qrcode:{qrcode_id}"))
        .await
        .unwrap();
    assert!(plain.is_empty());

    // 等待确认；凭证不正确
    let poll_body = json!({"qrcodeId": qrcode_id, "secret": secret});
    assert_eq!(
        post(&app, QRCODE_LOGIN, &headers, &poll_body).await,
        json!({"code": 0, "msg": "", "data": {"status": 0, "login": null}})
    );
    assert_eq!(
        post(
            &app,
            QRCODE_LOGIN,
            &headers,
            &json!({"qrcodeId": qrcode_id, "secret": "0".repeat(32)})
        )
        .await,
        qrcode_invalid()
    );

    // 确认要求登录（先于参数校验）；同一用户重复确认成功，其他用户不能覆盖
    let confirm = json!({"qrcodeId": qrcode_id});
    assert_eq!(
        post(&app, CONFIRM_QRCODE, &headers, &json!({})).await["code"],
        401
    );
    let auth = [
        ("tenant-id", header.as_str()),
        ("Authorization", bearer.as_str()),
    ];
    assert_eq!(
        post(&app, CONFIRM_QRCODE, &auth, &confirm).await,
        json!({"code": 0, "msg": "", "data": true})
    );
    assert_eq!(
        post(&app, CONFIRM_QRCODE, &auth, &confirm).await,
        json!({"code": 0, "msg": "", "data": true})
    );
    let other_auth = [
        ("tenant-id", header.as_str()),
        ("Authorization", other_bearer.as_str()),
    ];
    assert_eq!(
        post(&app, CONFIRM_QRCODE, &other_auth, &confirm).await,
        error(1_002_000_010, "二维码已被其他用户确认，请重新扫码")
    );
    let stored: HashMap<String, String> = redis.hgetall(&key).await.unwrap();
    assert_eq!(stored["userId"], user_id.to_string());
    assert_ne!(stored["userId"], other_id.to_string());

    // 别的租户读不到，也不会消费
    let stranger_header = stranger.to_string();
    assert_eq!(
        post(
            &app,
            QRCODE_LOGIN,
            &[("tenant-id", stranger_header.as_str())],
            &poll_body
        )
        .await,
        qrcode_invalid()
    );

    // 领取：状态 1 与独立的登录结果，记 LOGIN_QRCODE（105）日志；只能领取一次
    let claimed = post(&app, QRCODE_LOGIN, &headers, &poll_body).await;
    assert_eq!(claimed["code"], 0, "{claimed}");
    assert_eq!(claimed["data"]["status"], 1);
    assert_eq!(claimed["data"]["login"]["userId"], user_id);
    let logs = query(
        &app.db,
        "SELECT log_type, result FROM system_login_log WHERE tenant_id = ? AND username = ?",
        vec![tenant.into(), "rustqr001".into()],
    )
    .await;
    assert!(
        logs.iter()
            .any(|row| common::get_int(row, "log_type") == Some(105)
                && common::get_int(row, "result") == Some(0))
    );
    let exists: bool = redis.exists(&key).await.unwrap();
    assert!(!exists);
    assert_eq!(
        post(&app, QRCODE_LOGIN, &headers, &poll_body).await,
        qrcode_invalid()
    );
    assert_eq!(
        post(&app, CONFIRM_QRCODE, &auth, &confirm).await,
        qrcode_invalid()
    );

    // 确认后用户被删除：领取报用户不存在，二维码已被消费
    let created = create_qrcode(&app, &header).await;
    let id = created["qrcodeId"].as_str().unwrap();
    let delete_body = json!({"qrcodeId": id});
    assert_eq!(
        post(&app, CONFIRM_QRCODE, &other_auth, &delete_body).await["data"],
        true
    );
    execute(
        &app.db,
        "UPDATE system_users SET deleted = 1 WHERE id = ?",
        vec![other_id.into()],
    )
    .await;
    assert_eq!(
        post(
            &app,
            QRCODE_LOGIN,
            &headers,
            &json!({"qrcodeId": id, "secret": created["secret"]})
        )
        .await,
        error(1_002_003_003, "用户不存在")
    );
    let exists: bool = redis
        .exists(format!("auth_qrcode:{id}:{tenant}"))
        .await
        .unwrap();
    assert!(!exists);

    // 校验文案
    let good = "a".repeat(32);
    for (body, message) in [
        (json!({}), "二维码编号不能为空"),
        (json!({"qrcodeId": ""}), "二维码编号不能为空"),
        (json!({"qrcodeId": "A".repeat(32)}), "二维码编号格式不正确"),
        (json!({"qrcodeId": "a".repeat(31)}), "二维码编号格式不正确"),
    ] {
        assert_eq!(
            post(&app, CONFIRM_QRCODE, &auth, &body).await,
            invalid(message),
            "{body}"
        );
    }
    for (body, message) in [
        (json!({"secret": good}), "二维码编号不能为空"),
        (
            json!({"qrcodeId": "g".repeat(32), "secret": good}),
            "二维码编号格式不正确",
        ),
        (json!({"qrcodeId": good}), "领取凭证不能为空"),
        (
            json!({"qrcodeId": good, "secret": format!("{good}0")}),
            "领取凭证格式不正确",
        ),
    ] {
        assert_eq!(
            post(&app, QRCODE_LOGIN, &headers, &body).await,
            invalid(message),
            "{body}"
        );
    }
    assert_eq!(
        app.send(axum::http::Method::POST, CREATE_QRCODE, &[], None)
            .await,
        error(400, "请求的租户标识未传递，请进行排查")
    );

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn app_area_tree_is_permit_all_but_tenant_scoped() {
    let app = TestApp::new().await;
    let seed = common::SEED_TENANT_ID.to_string();
    let admin = common::SEED_ADMIN;
    let login = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", seed.as_str())],
            &json!({"username": admin.0, "password": admin.1}),
        )
        .await;
    let token = login["data"]["accessToken"].as_str().unwrap().to_owned();
    let admin_tree = app
        .get(
            "/admin-api/system/area/tree",
            &[
                ("tenant-id", seed.as_str()),
                ("Authorization", &format!("Bearer {token}")),
            ],
        )
        .await;
    assert_eq!(admin_tree["code"], 0);

    let tree = app
        .get("/app-api/system/area/tree", &[("tenant-id", seed.as_str())])
        .await;
    assert_eq!(tree, admin_tree);
    assert_eq!(tree["data"].as_array().unwrap().len(), 34);
    assert_eq!(
        app.get("/app-api/system/area/tree", &[]).await,
        error(400, "请求的租户标识未传递，请进行排查")
    );
    // 管理员令牌的用户类型与 /app-api 不符：403
    assert_eq!(
        app.get(
            "/app-api/system/area/tree",
            &[
                ("tenant-id", seed.as_str()),
                ("Authorization", &format!("Bearer {token}")),
            ],
        )
        .await["code"],
        403
    );
}
