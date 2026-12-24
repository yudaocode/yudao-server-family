//! 09-social 复核的真库用例，对照 Java 9be291b8：
//!
//! - 社交客户端、短信渠道、短信模板、邮箱账号、邮件模板、数据源的创建请求带 `id`：`BeanUtils.toBean` 复制进实体后
//!   单条 `insert`。MySQL（`IdType.AUTO`）照写，主键冲突为系统异常；PostgreSQL（`@KeySequence`）取序列值。
//! - 列表的模糊条件只含空白：`likeIfPresent` 用 `StringUtils.hasText` 判断，不生成条件。
//! - 公众号授权地址的回调地址：`GlobalAuthUtils.urlEncode`，空格是 `%20`、`*` 是 `%2A`。
//! - 站内信模板、邮件模板的编码有多行：`selectOne` 抛异常，创建与发送都是系统异常，不取其中一行。
//!
//! 每个用例的数据都带自己的前缀，结束时按前缀删除。

mod common;

use common::{DATABASE_URL_ENV, Fixture, TestApp, encode, execute, is_postgres, query};
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};

/// 显式编号与表内现有最大编号之间留出的间隔，避开自增或序列刚发出的值。
const ID_GAP: i64 = 1_000;

/// 创建接口、表、名称列。
const CASES: [(&str, &str, &str); 6] = [
    ("system/social-client", "system_social_client", "name"),
    ("system/sms-channel", "system_sms_channel", "signature"),
    ("system/sms-template", "system_sms_template", "code"),
    ("system/mail-account", "system_mail_account", "mail"),
    ("system/mail-template", "system_mail_template", "code"),
    (
        "infra/data-source-config",
        "infra_data_source_config",
        "name",
    ),
];

/// 列表接口与它的全部模糊条件。
const LIKES: [(&str, &[&str]); 26] = [
    ("system/dict-type/page", &["name", "type"]),
    ("system/dict-data/page", &["label"]),
    ("system/notice/page", &["title"]),
    ("system/social-client/page", &["name", "clientId"]),
    ("system/social-user/page", &["nickname", "openid"]),
    ("system/mail-account/page", &["mail", "username"]),
    ("system/mail-template/page", &["code", "name"]),
    ("system/sms-channel/page", &["signature"]),
    (
        "system/sms-template/page",
        &["code", "content", "apiTemplateId"],
    ),
    ("system/sms-log/page", &["mobile"]),
    ("system/notify-template/page", &["code", "name"]),
    ("system/notify-message/page", &["templateCode"]),
    ("system/menu/list", &["name"]),
    ("system/user/page", &["username", "mobile"]),
    ("system/login-log/page", &["userIp", "username"]),
    ("system/operate-log/page", &["type", "subType", "action"]),
    (
        "system/tenant/page",
        &["name", "contactName", "contactMobile"],
    ),
    ("system/tenant-package/page", &["name", "remark"]),
    ("infra/config/page", &["name", "key"]),
    ("infra/file-config/page", &["name"]),
    ("infra/file/page", &["path", "type"]),
    ("infra/job/page", &["name", "handlerName"]),
    ("infra/job-log/page", &["handlerName"]),
    ("infra/api-access-log/page", &["requestUrl"]),
    ("infra/api-error-log/page", &["requestUrl"]),
    (
        "infra/codegen/table/page",
        &["tableName", "tableComment", "className"],
    ),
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

    async fn create(&self, app: &TestApp, path: &str, body: &Json) -> Json {
        app.post_json(&format!("/admin-api/{path}/create"), &self.headers(), body)
            .await
    }

    /// 列表接口的总数；菜单列表不分页，取行数。
    async fn total(&self, app: &TestApp, path: &str, filter: &str) -> i64 {
        let body = app
            .get(
                &format!("/admin-api/{path}?pageNo=1&pageSize=1{filter}"),
                &self.headers(),
            )
            .await;
        assert_eq!(body["code"], 0, "{path}{filter}: {body}");
        match body["data"].as_array() {
            Some(list) => i64::try_from(list.len()).unwrap(),
            None => long(&body["data"]["total"]),
        }
    }
}

async fn super_admin(app: &TestApp, fixture: &Fixture, tenant: i64, username: &str) -> Session {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    let tenant = tenant.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": username, "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    Session {
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
        tenant,
    }
}

/// `JsonLong` 的值（数字或字符串）。
fn long(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|text| text.parse().ok()))
        .unwrap_or_else(|| panic!("不是整数: {value}"))
}

fn id_of(body: &Json) -> i64 {
    assert_eq!(body["code"], 0, "{body}");
    long(&body["data"])
}

/// 测试库连接串换成数据源请求的 `url`、`username`、`password`。
fn data_source_body(name: &str) -> Json {
    let url = url::Url::parse(&std::env::var(DATABASE_URL_ENV).unwrap()).unwrap();
    let (scheme, params) = if url.scheme() == "mysql" {
        ("mysql", "useSSL=false&serverTimezone=Asia/Shanghai")
    } else {
        ("postgresql", "sslmode=disable&currentSchema=public")
    };
    let decode = |text: &str| {
        percent_encoding::percent_decode_str(text)
            .decode_utf8_lossy()
            .into_owned()
    };
    json!({
        "name": name,
        "url": format!(
            "jdbc:{scheme}://{}:{}{}?{params}",
            url.host_str().unwrap(),
            url.port().unwrap(),
            url.path()
        ),
        "username": decode(url.username()),
        "password": decode(url.password().unwrap()),
    })
}

/// 创建请求；`name` 写进名称列，同时作为业务键。
fn request(path: &str, name: &str, social_type: i32, channel: i64) -> Json {
    match path {
        "system/social-client" => json!({
            "name": name, "socialType": social_type, "userType": 2,
            "clientId": format!("{name}-id"), "clientSecret": "rust-it-placeholder", "status": 0
        }),
        "system/sms-channel" => json!({
            "signature": name, "code": "DEBUG_DING_TALK", "status": 0,
            "apiKey": "rust-it-placeholder", "apiSecret": "rust-it-placeholder"
        }),
        "system/sms-template" => json!({
            "type": 2, "status": 0, "code": name, "name": name, "content": "您好{name}",
            "apiTemplateId": "rust-it", "channelId": channel
        }),
        "system/mail-account" => json!({
            "mail": name, "username": "rust-it", "password": "rust-it-placeholder",
            "host": "127.0.0.1", "port": 1, "sslEnable": false, "starttlsEnable": false, "timeout": 1000
        }),
        "system/mail-template" => json!({
            "name": name, "code": name, "accountId": 1, "nickname": "rust-it",
            "title": "标题", "content": "正文", "status": 0
        }),
        "infra/data-source-config" => data_source_body(name),
        other => panic!("没有请求体: {other}"),
    }
}

/// 短信签名最长 12 个字符，邮箱账号要求邮箱格式。
fn label(path: &str, prefix: &str, suffix: &str) -> String {
    match path {
        "system/mail-account" => format!("{prefix}{suffix}@example.org"),
        _ => format!("{prefix}{suffix}"),
    }
}

/// 按编号读出名称列。
async fn name_at(db: &DatabaseConnection, table: &str, column: &str, id: i64) -> Option<String> {
    query(
        db,
        &format!("SELECT {column} AS label FROM {table} WHERE id = ? AND deleted = 0"),
        vec![id.into()],
    )
    .await
    .first()
    .map(|row| row.try_get::<String>("", "label").unwrap())
}

async fn delete_by_prefix(db: &DatabaseConnection, prefix: &str) {
    for (_, table, column) in CASES {
        execute(
            db,
            &format!("DELETE FROM {table} WHERE {column} LIKE ?"),
            vec![format!("{prefix}%").into()],
        )
        .await;
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn config_create_keeps_request_id_like_java() {
    const PREFIX: &str = "ritid";
    let app = TestApp::new().await;
    let postgres = is_postgres(&app.db);
    let fixture = Fixture::new("cfg-id");
    fixture.cleanup(&app.db).await;
    delete_by_prefix(&app.db, PREFIX).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustcfgid").await;
    let channel = id_of(
        &admin
            .create(
                &app,
                "system/sms-channel",
                &request("system/sms-channel", &format!("{PREFIX}ch"), 0, 0),
            )
            .await,
    );

    let mut wrong = Vec::new();
    for (path, table, column) in CASES {
        let max = query(
            &app.db,
            &format!("SELECT CAST(COALESCE(MAX(id), 0) AS SIGNED) AS m FROM {table}"),
            vec![],
        )
        .await[0]
            .try_get::<i64>("", "m")
            .unwrap();
        let explicit = max + ID_GAP;
        let (first, second) = (label(path, PREFIX, "1"), label(path, PREFIX, "2"));
        let mut body = request(path, &first, 10, channel);
        body["id"] = json!(explicit);
        let created = id_of(&admin.create(&app, path, &body).await);
        assert_eq!(
            name_at(&app.db, table, column, created).await,
            Some(first.clone()),
            "{path}：按返回的编号落库"
        );
        // 同一编号、不同业务键
        let mut body = request(path, &second, 20, channel);
        body["id"] = json!(explicit);
        let again = admin.create(&app, path, &body).await;
        if postgres {
            assert_ne!(created, explicit, "{path}：PostgreSQL 取序列值");
            let other = id_of(&again);
            assert!(other != explicit && other != created, "{path}: {other}");
        } else if created != explicit {
            wrong.push(path);
        } else {
            assert_eq!(
                (&again["code"], &again["msg"]),
                (&json!(500), &json!("系统异常")),
                "{path}: {again}"
            );
            assert_eq!(
                name_at(&app.db, table, column, explicit).await,
                Some(first),
                "{path}：原来的行不变"
            );
        }
    }
    delete_by_prefix(&app.db, PREFIX).await;
    execute(
        &app.db,
        "DELETE FROM system_social_client WHERE tenant_id = ?",
        vec![tenant.into()],
    )
    .await;
    fixture.cleanup(&app.db).await;
    assert!(wrong.is_empty(), "没有照写请求的编号：{wrong:?}");
}

/// 给没有种子数据、创建接口又不方便造的表各放一行。
async fn insert_rows(db: &DatabaseConnection, tenant: i64) {
    for sql in [
        "INSERT INTO system_notice (title, content, type, status, tenant_id) VALUES ('ritbl', 'x', 1, 0, ?)",
        "INSERT INTO system_social_user (id, type, openid, raw_token_info, nickname, raw_user_info, code, tenant_id) \
         VALUES (99000001, 20, 'ritbl', '{}', 'ritbl', '{}', 'x', ?)",
        "INSERT INTO system_notify_message (user_id, user_type, template_id, template_code, template_nickname, \
         template_content, template_type, template_params, read_status, tenant_id) \
         VALUES (1, 2, 1, 'ritbl', 'x', 'x', 1, '{}', false, ?)",
        "INSERT INTO system_operate_log (user_id, type, sub_type, biz_id, action, tenant_id) \
         VALUES (1, 'ritbl', 'ritbl', 1, 'ritbl', ?)",
        "INSERT INTO infra_api_access_log (application_name, user_ip, user_agent, begin_time, end_time, duration, \
         request_url, tenant_id) VALUES ('ritbl', '127.0.0.1', 'x', NOW(), NOW(), 1, '/ritbl', ?)",
        "INSERT INTO infra_api_error_log (trace_id, user_id, user_type, application_name, request_method, request_url, \
         request_params, user_ip, user_agent, exception_time, exception_name, exception_message, \
         exception_root_cause_message, exception_stack_trace, exception_class_name, exception_file_name, \
         exception_method_name, exception_line_number, process_status, tenant_id) \
         VALUES ('', 0, 2, 'ritbl', 'GET', '/ritbl', '{}', '127.0.0.1', 'x', NOW(), \
         'E', 'm', 'r', 's', '', '', '', 0, 0, ?)",
    ] {
        execute(db, sql, vec![tenant.into()]).await;
    }
    for sql in [
        "INSERT INTO system_sms_log (channel_id, channel_code, template_id, template_code, template_type, \
         template_content, template_params, api_template_id, mobile) \
         VALUES (0, 'ALIYUN', 0, 'ritbl', 1, '', '{}', 'x', '13800000000')",
        "INSERT INTO infra_file (config_id, name, path, url, type, size) \
         VALUES (0, 'ritbl', 'ritbl.txt', 'http://127.0.0.1/ritbl.txt', 'text/plain', 1)",
        "INSERT INTO infra_job_log (job_id, handler_name, execute_index, begin_time, status) \
         VALUES (0, 'ritbl', 1, NOW(), 1)",
        "INSERT INTO infra_codegen_table (data_source_config_id, table_name, table_comment, module_name, \
         business_name, class_name, class_comment, author, front_type) \
         VALUES (0, 'ritbl', 'ritbl', 'x', 'x', 'Ritbl', 'x', 'x', 20)",
    ] {
        execute(db, sql, vec![]).await;
    }
}

async fn delete_rows(db: &DatabaseConnection) {
    for (table, column) in [
        ("system_notice", "title"),
        ("system_social_user", "openid"),
        ("system_notify_message", "template_code"),
        ("system_notify_template", "code"),
        ("system_operate_log", "type"),
        ("infra_api_access_log", "application_name"),
        ("infra_api_error_log", "application_name"),
        ("system_sms_log", "template_code"),
        ("infra_file", "name"),
        ("infra_job_log", "handler_name"),
        ("infra_codegen_table", "table_name"),
    ] {
        execute(
            db,
            &format!("DELETE FROM {table} WHERE {column} = 'ritbl'"),
            vec![],
        )
        .await;
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn blank_like_filter_is_ignored_like_java() {
    const PREFIX: &str = "ritbl";
    let app = TestApp::new().await;
    let fixture = Fixture::new("blank");
    fixture.cleanup(&app.db).await;
    delete_by_prefix(&app.db, PREFIX).await;
    delete_rows(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustblank").await;
    let mut channel = 0;
    for (path, _, _) in CASES {
        if path == "infra/data-source-config" {
            continue; // 数据源列表没有查询条件
        }
        let body = request(path, &label(path, PREFIX, "1"), 10, channel);
        let id = id_of(&admin.create(&app, path, &body).await);
        if path == "system/sms-channel" {
            channel = id;
        }
    }
    id_of(
        &admin
            .create(
                &app,
                "system/notify-template",
                &json!({"name": "ritbl", "code": "ritbl", "nickname": "x", "content": "x", "type": 1, "status": 0}),
            )
            .await,
    );
    insert_rows(&app.db, tenant).await;

    // 空格加制表符：当成条件时一行也匹配不到。请求本身会写访问日志，只比较不少于无条件时的总数
    let mut wrong = Vec::new();
    for (path, names) in LIKES {
        let all = admin.total(&app, path, "").await;
        assert!(all > 0, "{path} 没有数据，比较没有意义");
        for name in names {
            let blank = admin.total(&app, path, &format!("&{name}=%20%09")).await;
            if blank < all {
                wrong.push(format!("{path} {name}"));
            }
        }
    }
    delete_by_prefix(&app.db, PREFIX).await;
    delete_rows(&app.db).await;
    fixture.cleanup(&app.db).await;
    assert!(
        wrong.is_empty(),
        "空白条件应忽略，共 {} 处：{wrong:#?}",
        wrong.len()
    );
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn wechat_mp_redirect_uri_is_encoded_like_justauth() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("mp-url");
    fixture.cleanup(&app.db).await;
    delete_by_prefix(&app.db, "ritmp").await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustmpurl").await;
    let body = request("system/social-client", "ritmp", 31, 0);
    id_of(&admin.create(&app, "system/social-client", &body).await);
    let body = app
        .get(
            &format!(
                "/admin-api/system/auth/social-auth-redirect?type=31&redirectUri={}",
                encode("https://example.com/c*b~?q=*&r=~ x")
            ),
            &[("tenant-id", admin.tenant.as_str())],
        )
        .await;
    delete_by_prefix(&app.db, "ritmp").await;
    fixture.cleanup(&app.db).await;
    assert_eq!(body["code"], 0, "{body}");
    let url = body["data"].as_str().unwrap();
    assert!(
        url.contains(
            "&redirect_uri=https%3A%2F%2Fexample.com%2Fc%2Ab%7E%3Fq%3D%2A%26r%3D%7E%20x&response_type=code&"
        ),
        "回调地址编码不对：{url}"
    );
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn duplicate_template_code_is_system_error_like_java() {
    async fn delete(db: &DatabaseConnection) {
        for table in ["system_notify_template", "system_mail_template"] {
            execute(
                db,
                &format!("DELETE FROM {table} WHERE code = 'ritdup'"),
                vec![],
            )
            .await;
        }
    }
    let app = TestApp::new().await;
    let fixture = Fixture::new("dup");
    fixture.cleanup(&app.db).await;
    delete(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustdup").await;
    // 表上没有唯一索引，并发创建或导入数据都可能留下同编码的两行
    for _ in 0..2 {
        execute(
            &app.db,
            "INSERT INTO system_notify_template (name, code, nickname, content, type, params, status) \
             VALUES ('ritdup', 'ritdup', 'x', 'x', 1, '[]', 0)",
            vec![],
        )
        .await;
        execute(
            &app.db,
            "INSERT INTO system_mail_template (name, code, account_id, title, content, params, status) \
             VALUES ('ritdup', 'ritdup', 1, 'x', 'x', '[]', 0)",
            vec![],
        )
        .await;
    }
    let mut wrong = Vec::new();
    for (path, body) in [
        (
            "system/notify-template/create",
            json!({"name": "x", "code": "ritdup", "nickname": "x", "content": "x", "type": 1, "status": 0}),
        ),
        (
            "system/notify-template/send-notify",
            json!({"userId": 1, "userType": 2, "templateCode": "ritdup", "templateParams": {}}),
        ),
        (
            "system/mail-template/create",
            json!({"name": "x", "code": "ritdup", "accountId": 1, "nickname": "x", "title": "x", "content": "x", "status": 0}),
        ),
        (
            "system/mail-template/send-mail",
            json!({"toMails": ["a@example.org"], "templateCode": "ritdup", "templateParams": {}}),
        ),
    ] {
        let result = app
            .post_json(&format!("/admin-api/{path}"), &admin.headers(), &body)
            .await;
        if (&result["code"], &result["msg"]) != (&json!(500), &json!("系统异常")) {
            wrong.push(format!("{path}: {result}"));
        }
    }
    delete(&app.db).await;
    fixture.cleanup(&app.db).await;
    assert!(
        wrong.is_empty(),
        "多行应为系统异常，共 {} 处：{wrong:#?}",
        wrong.len()
    );
}
