//! 真实 MySQL + Redis 集成测试的公共部分。
//!
//! 连接 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL` 指向的专用库，MySQL 用仓库根
//! `sql/mysql/ruoyi-vue-pro.sql` 初始化。用例自己创建和清理数据，不要指向开发或生产库。
//! 起库方法见 `rust/AGENTS.md` 第 12 节。

#![allow(dead_code)] // 各测试文件只用到其中一部分

use axum::body::Body;
use axum::http::{Method, Request, StatusCode, header};
use http_body_util::BodyExt;
use sea_orm::{ConnectionTrait, DatabaseConnection, ExecResult, QueryResult, Statement, Value};
use serde_json::Value as Json;
use tower::ServiceExt;
use yudao_framework::redis::RedisConnection;
use yudao_module_system::{Ctx, SystemConfig};

pub const DATABASE_URL_ENV: &str = "YUDAO_TEST_DATABASE_URL";
pub const REDIS_URL_ENV: &str = "YUDAO_TEST_REDIS_URL";

pub async fn connect() -> DatabaseConnection {
    let url = std::env::var(DATABASE_URL_ENV).unwrap_or_else(|_| {
        panic!("未设置 {DATABASE_URL_ENV}，起库方法见 rust/AGENTS.md 第 12 节")
    });
    yudao_framework::db::connect(&url)
        .await
        .expect("连接测试库失败")
}

pub async fn connect_redis() -> RedisConnection {
    let url = std::env::var(REDIS_URL_ENV)
        .unwrap_or_else(|_| panic!("未设置 {REDIS_URL_ENV}，起库方法见 rust/AGENTS.md 第 12 节"));
    yudao_framework::redis::connect(&url)
        .await
        .expect("连接测试 Redis 失败")
}

/// 测试默认的组装开关：主库连接串取测试库。
pub fn options() -> yudao_server::AppOptions {
    yudao_server::AppOptions {
        database_url: std::env::var(DATABASE_URL_ENV).ok(),
        ..yudao_server::AppOptions::default()
    }
}

/// 测试用的应用：真实数据库与 Redis，配置可调。
#[derive(Clone)]
pub struct TestApp {
    pub db: DatabaseConnection,
    pub redis: RedisConnection,
    pub config: SystemConfig,
    /// [`TestApp::serve`] 之后，所有请求都走这份路由（与 WebSocket/SSE 共用同一个推送中心）。
    pub served: Option<axum::Router>,
    /// [`TestApp::serve`] 组装出的调度器（未启动），用于断言内存调度与库表一致。
    pub scheduler: Option<yudao_module_infra::JobScheduler>,
    /// [`TestApp::serve`] 组装出的推送中心，总线发送器由用例自行启动。
    pub push: Option<yudao_framework::push::PushHub>,
}

impl TestApp {
    /// 默认关闭登录验证码（对应 Java `yudao.captcha.enable: false`）；开启路径的用例显式打开。
    pub async fn new() -> Self {
        Self {
            db: connect().await,
            redis: connect_redis().await,
            config: SystemConfig {
                captcha_enable: false,
                ..SystemConfig::default()
            },
            served: None,
            scheduler: None,
            push: None,
        }
    }

    pub fn with_captcha(mut self) -> Self {
        self.config.captcha_enable = true;
        self
    }

    /// 组装应用并在随机端口上真实监听，返回地址；之后的请求与长连接共用这份应用。
    pub async fn serve(&mut self, options: yudao_server::AppOptions) -> std::net::SocketAddr {
        let app = yudao_server::assemble(
            Ctx::new(self.db.clone(), self.redis.clone(), self.config.clone()).unwrap(),
            options,
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let router = app.router.clone();
        tokio::spawn(async move {
            axum::serve(
                listener,
                router.into_make_service_with_connect_info::<std::net::SocketAddr>(),
            )
            .await
            .unwrap();
        });
        self.served = Some(app.router);
        self.scheduler = Some(app.scheduler);
        self.push = Some(app.push);
        addr
    }

    pub fn router(&self) -> axum::Router {
        if let Some(router) = &self.served {
            return router.clone();
        }
        yudao_server::app(
            Ctx::new(self.db.clone(), self.redis.clone(), self.config.clone()).unwrap(),
            options(),
        )
    }

    /// 发送请求，断言 HTTP 200 与 JSON，返回响应体。
    pub async fn call(&self, request: Request<Body>) -> Json {
        let response = self.router().oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let content_type = response.headers()[header::CONTENT_TYPE]
            .to_str()
            .unwrap()
            .to_owned();
        assert!(
            content_type.starts_with("application/json"),
            "{content_type}"
        );
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        serde_json::from_slice(&bytes).unwrap()
    }

    /// 发送请求，返回原始响应（下载等非 JSON 场景）。
    pub async fn raw(
        &self,
        request: Request<Body>,
    ) -> (StatusCode, axum::http::HeaderMap, Vec<u8>) {
        let response = self.router().oneshot(request).await.unwrap();
        let status = response.status();
        let headers = response.headers().clone();
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        (status, headers, bytes.to_vec())
    }

    pub async fn get(&self, uri: &str, headers: &[(&str, &str)]) -> Json {
        self.call(build(Method::GET, uri, headers, None)).await
    }

    pub async fn post_json(&self, uri: &str, headers: &[(&str, &str)], body: &Json) -> Json {
        self.call(build(Method::POST, uri, headers, Some(body)))
            .await
    }

    pub async fn send(
        &self,
        method: Method,
        uri: &str,
        headers: &[(&str, &str)],
        body: Option<&Json>,
    ) -> Json {
        self.call(build(method, uri, headers, body)).await
    }
}

pub fn build(
    method: Method,
    uri: &str,
    headers: &[(&str, &str)],
    body: Option<&Json>,
) -> Request<Body> {
    let mut request = Request::builder().method(method).uri(uri);
    for (name, value) in headers {
        request = request.header(*name, *value);
    }
    match body {
        Some(body) => request
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(serde_json::to_vec(body).unwrap()))
            .unwrap(),
        None => request.body(Body::empty()).unwrap(),
    }
}

pub async fn execute(db: &DatabaseConnection, sql: &str, values: Vec<Value>) -> ExecResult {
    let statement = Statement::from_sql_and_values(db.get_database_backend(), sql, values);
    db.execute_raw(statement).await.expect("执行测试 SQL 失败")
}

pub async fn query(db: &DatabaseConnection, sql: &str, values: Vec<Value>) -> Vec<QueryResult> {
    let statement = Statement::from_sql_and_values(db.get_database_backend(), sql, values);
    db.query_all_raw(statement).await.expect("执行测试查询失败")
}

/// 兼容旧用例：以 GET 调用组装好的 app，返回响应体。
pub async fn get_json(app: &TestApp, uri: &str, headers: &[(&str, &str)]) -> Json {
    app.get(uri, headers).await
}

/// 查询参数按 `application/x-www-form-urlencoded` 编码。
pub fn encode(value: &str) -> String {
    form_urlencoded::byte_serialize(value.as_bytes()).collect()
}

/// 种子数据：租户 1「芋道源码」、用户 1 `admin`/`admin123`（超级管理员）。
pub const SEED_TENANT_ID: i64 = 1;
pub const SEED_ADMIN: (&str, &str) = ("admin", "admin123");

/// 测试租户与用户，名称以 `rust-it` 开头，结束时调用 [`Fixture::cleanup`]。
pub struct Fixture {
    pub tag: String,
}

impl Fixture {
    pub fn new(tag: &str) -> Self {
        Self {
            tag: format!("rust-it-{tag}"),
        }
    }

    /// 新建租户，返回编号。
    pub async fn tenant(
        &self,
        db: &DatabaseConnection,
        suffix: &str,
        status: i32,
        expire: &str,
    ) -> i64 {
        let result = execute(
            db,
            "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) \
             VALUES (?, 'rust-it', ?, '', 0, ?, 100)",
            vec![format!("{}-{suffix}", self.tag).into(), status.into(), expire.into()],
        )
        .await;
        i64::try_from(result.last_insert_id()).unwrap()
    }

    /// 新建用户（密码 BCrypt），返回编号。
    pub async fn user(
        &self,
        db: &DatabaseConnection,
        tenant_id: i64,
        username: &str,
        password: &str,
        status: i32,
    ) -> i64 {
        let hash = bcrypt::hash(password, 4).unwrap();
        let result = execute(
            db,
            "INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES (?, ?, ?, ?, ?)",
            vec![
                username.into(),
                hash.into(),
                format!("{}-nick", self.tag).into(),
                status.into(),
                tenant_id.into(),
            ],
        )
        .await;
        i64::try_from(result.last_insert_id()).unwrap()
    }

    /// 新建角色，返回编号。
    pub async fn role(
        &self,
        db: &DatabaseConnection,
        tenant_id: i64,
        code: &str,
        status: i32,
    ) -> i64 {
        let result = execute(
            db,
            "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) \
             VALUES (?, ?, 0, 1, '', ?, 2, ?)",
            vec![
                format!("{}-{code}", self.tag).into(),
                code.into(),
                status.into(),
                tenant_id.into(),
            ],
        )
        .await;
        i64::try_from(result.last_insert_id()).unwrap()
    }

    pub async fn user_role(
        &self,
        db: &DatabaseConnection,
        tenant_id: i64,
        user_id: i64,
        role_id: i64,
    ) {
        execute(
            db,
            "INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (?, ?, ?)",
            vec![user_id.into(), role_id.into(), tenant_id.into()],
        )
        .await;
    }

    pub async fn role_menu(
        &self,
        db: &DatabaseConnection,
        tenant_id: i64,
        role_id: i64,
        menu_id: i64,
    ) {
        execute(
            db,
            "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (?, ?, ?)",
            vec![role_id.into(), menu_id.into(), tenant_id.into()],
        )
        .await;
    }

    /// 删除本 fixture 建的租户及其下的用户、角色、授权、令牌、登录日志。
    pub async fn cleanup(&self, db: &DatabaseConnection) {
        let pattern = format!("{}%", self.tag);
        let tenants: Vec<i64> = query(
            db,
            "SELECT id FROM system_tenant WHERE name LIKE ?",
            vec![pattern.clone().into()],
        )
        .await
        .iter()
        .map(|row| row.try_get::<i64>("", "id").unwrap())
        .collect();
        for tenant_id in tenants {
            for table in [
                "system_users",
                "system_role",
                "system_user_role",
                "system_role_menu",
                "system_oauth2_access_token",
                "system_oauth2_refresh_token",
                "system_login_log",
                "system_operate_log",
                "system_dept",
                "system_post",
                "system_user_post",
                "infra_api_access_log",
                "infra_api_error_log",
                "system_notice",
                "system_notify_message",
                "system_social_client",
                "system_social_user",
                "system_social_user_bind",
            ] {
                execute(
                    db,
                    &format!("DELETE FROM {table} WHERE tenant_id = ?"),
                    vec![tenant_id.into()],
                )
                .await;
            }
        }
        execute(
            db,
            "DELETE FROM system_tenant WHERE name LIKE ?",
            vec![pattern.into()],
        )
        .await;
    }
}
