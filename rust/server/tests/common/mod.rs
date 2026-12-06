//! 真实数据库（MySQL 或 PostgreSQL）+ Redis 集成测试的公共部分。
//!
//! 连接 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL` 指向的专用库，用仓库根
//! `sql/mysql/ruoyi-vue-pro.sql` 或 `sql/postgresql/ruoyi-vue-pro.sql` 初始化。用例的 SQL 按 MySQL
//! 写，PostgreSQL 下经 [`dialect`] 改写；方言差异较大的语句由用例按 [`is_postgres`] 分别给出。
//! 用例自己创建和清理数据，不要指向开发或生产库。
//! 起库方法见 `rust/AGENTS.md` 第 12 节。

#![allow(dead_code)] // 各测试文件只用到其中一部分

use axum::body::Body;
use axum::http::{Method, Request, StatusCode, header};
use http_body_util::BodyExt;
use sea_orm::{
    ConnectionTrait, DatabaseConnection, DbBackend, ExecResult, QueryResult, Statement, Value,
};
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
    let db = yudao_framework::db::connect(&url)
        .await
        .expect("连接测试库失败");
    skip_seeded_tenant_ids(&db).await;
    db
}

static TENANT_SEQ_READY: tokio::sync::OnceCell<()> = tokio::sync::OnceCell::const_new();

/// 测试数据准备：新建的租户不落在种子数据已用的租户编号上。
///
/// 原样的 PostgreSQL 脚本里 `system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为
/// 167～172 的「租户管理员」角色（对应的租户行不在脚本里）；MySQL 脚本的 `AUTO_INCREMENT` 为 173，不受影响。
/// 测试新建的租户取到这些编号时会带上种子角色（如创建租户报「已经存在名为【租户管理员】的角色」），结果取决于
/// 用例先后。每个测试进程第一次连接时，把序列推到 `system_tenant` 与所有带 `tenant_id` 列的表里已用的最大
/// 编号，只前移不回退；之后本进程的用例才开始建租户（`OnceCell` 让并发的首次连接等待同一次准备），各测试
/// 二进制依次运行。只改专用测试库的序列值，根 SQL 保持 Java 原样。
async fn skip_seeded_tenant_ids(db: &DatabaseConnection) {
    if !is_postgres(db) {
        return;
    }
    TENANT_SEQ_READY
        .get_or_init(|| async {
            let tables = query(
                db,
                "SELECT DISTINCT CAST(table_name AS text) AS name FROM information_schema.columns \
                 WHERE table_schema = current_schema() AND column_name = 'tenant_id'",
                vec![],
            )
            .await;
            let mut used = max_of(db, "SELECT MAX(id) AS m FROM system_tenant").await;
            for table in &tables {
                let name: String = table.try_get("", "name").unwrap();
                let sql = format!("SELECT MAX(tenant_id) AS m FROM \"{name}\"");
                used = used.max(max_of(db, &sql).await);
            }
            // 新建的序列 `is_called` 为假，下一个值就是 `last_value` 本身，所以相等时也要设置
            let current = max_of(db, "SELECT last_value AS m FROM system_tenant_seq").await;
            if current <= used {
                query(
                    db,
                    "SELECT setval('system_tenant_seq', ?) AS m",
                    vec![used.into()],
                )
                .await;
            }
        })
        .await;
}

async fn max_of(db: &DatabaseConnection, sql: &str) -> i64 {
    query(db, sql, vec![])
        .await
        .first()
        .and_then(|row| get_int(row, "m"))
        .unwrap_or(0)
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
    /// [`TestApp::serve`] 之后，所有请求都走这份路由（与 WebSocket/SSE 共用同一组发送器）。
    pub served: Option<axum::Router>,
    /// [`TestApp::serve`] 组装出的调度器（未启动），用于断言内存调度与库表一致。
    pub scheduler: Option<yudao_module_infra::JobScheduler>,
    /// [`TestApp::serve`] 组装出的 WebSocket 发送器，总线发送器由用例自行启动。
    pub websocket: Option<yudao_framework::websocket::WebSocketMessageSender>,
    /// [`TestApp::serve`] 组装出的 SSE 发送器，总线发送器由用例自行启动。
    pub sse: Option<yudao_framework::sse::SseMessageSender>,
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
            websocket: None,
            sse: None,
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
        self.websocket = Some(app.websocket);
        self.sse = Some(app.sse);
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

/// 测试 SQL 的执行结果：MySQL 取驱动的自增主键；PostgreSQL 取 `RETURNING id`。
pub struct Executed {
    rows_affected: u64,
    last_insert_id: u64,
}

impl Executed {
    pub fn rows_affected(&self) -> u64 {
        self.rows_affected
    }

    pub fn last_insert_id(&self) -> u64 {
        self.last_insert_id
    }
}

/// 执行测试 SQL。SQL 按 MySQL 写，PostgreSQL 下经 [`dialect`] 改写。
pub async fn execute(db: &DatabaseConnection, sql: &str, values: Vec<Value>) -> Executed {
    let backend = db.get_database_backend();
    if backend == DbBackend::Postgres {
        let (sql, returning) = dialect(backend, sql);
        let statement = Statement::from_sql_and_values(backend, sql, values);
        if returning {
            let rows = db
                .query_all_raw(statement)
                .await
                .expect("执行测试 SQL 失败");
            let last_insert_id = rows
                .last()
                .map(|row| row.try_get::<i64>("", "id").unwrap())
                .unwrap_or_default();
            return Executed {
                rows_affected: rows.len() as u64,
                last_insert_id: u64::try_from(last_insert_id).unwrap(),
            };
        }
        let result: ExecResult = db.execute_raw(statement).await.expect("执行测试 SQL 失败");
        return Executed {
            rows_affected: result.rows_affected(),
            last_insert_id: 0,
        };
    }
    let statement = Statement::from_sql_and_values(backend, sql, values);
    let result = db.execute_raw(statement).await.expect("执行测试 SQL 失败");
    Executed {
        rows_affected: result.rows_affected(),
        last_insert_id: result.last_insert_id(),
    }
}

pub async fn query(db: &DatabaseConnection, sql: &str, values: Vec<Value>) -> Vec<QueryResult> {
    let backend = db.get_database_backend();
    let (sql, _) = dialect(backend, sql);
    let statement = Statement::from_sql_and_values(backend, sql, values);
    db.query_all_raw(statement).await.expect("执行测试查询失败")
}

/// 读整数列：MySQL `tinyint`/`int` 与 PostgreSQL `int2`/`int4`/`int8` 的解码类型不同，依次尝试。
pub fn get_int(row: &QueryResult, column: &str) -> Option<i64> {
    if let Ok(value) = row.try_get::<Option<i64>>("", column) {
        return value;
    }
    if let Ok(value) = row.try_get::<Option<i32>>("", column) {
        return value.map(i64::from);
    }
    if let Ok(value) = row.try_get::<Option<i16>>("", column) {
        return value.map(i64::from);
    }
    row.try_get::<Option<i8>>("", column)
        .unwrap_or_else(|error| panic!("{column} 不是整数列：{error}"))
        .map(i64::from)
}

/// 建一个临时触发器：`event`（如 `BEFORE UPDATE`）时 `condition` 成立就让写入失败，用于验证回滚。
/// `condition` 用 `NEW.x`/`OLD.x` 写，两种库语法相同。只建在本轮专用库，用例结束调用
/// [`drop_fail_trigger`]。
pub async fn create_fail_trigger(
    db: &DatabaseConnection,
    name: &str,
    table: &str,
    event: &str,
    condition: &str,
) {
    drop_fail_trigger(db, name, table).await;
    if is_postgres(db) {
        db.execute_unprepared(&format!(
            "CREATE FUNCTION {name}_fn() RETURNS trigger LANGUAGE plpgsql AS $$ \
             BEGIN IF {condition} THEN RAISE EXCEPTION 'rust-it {name}'; END IF; RETURN NEW; END $$"
        ))
        .await
        .unwrap();
        db.execute_unprepared(&format!(
            "CREATE TRIGGER {name} {event} ON {table} FOR EACH ROW EXECUTE FUNCTION {name}_fn()"
        ))
        .await
        .unwrap();
    } else {
        db.execute_unprepared(&format!(
            "CREATE TRIGGER {name} {event} ON {table} FOR EACH ROW \
             BEGIN IF {condition} THEN \
             SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'rust-it {name}'; END IF; END"
        ))
        .await
        .unwrap();
    }
}

pub async fn drop_fail_trigger(db: &DatabaseConnection, name: &str, table: &str) {
    if is_postgres(db) {
        db.execute_unprepared(&format!("DROP TRIGGER IF EXISTS {name} ON {table}"))
            .await
            .unwrap();
        db.execute_unprepared(&format!("DROP FUNCTION IF EXISTS {name}_fn()"))
            .await
            .unwrap();
    } else {
        db.execute_unprepared(&format!("DROP TRIGGER IF EXISTS {name}"))
            .await
            .unwrap();
    }
}

pub fn is_postgres(db: &DatabaseConnection) -> bool {
    db.get_database_backend() == DbBackend::Postgres
}

/// 把按 MySQL 写的测试 SQL 改写成 PostgreSQL（MySQL 原样返回）：
/// - `?` 占位符改成 `$1`、`$2`……，反引号标识符改成双引号；
/// - `b'0'`/`b'1'`（`deleted` 等位列）改成 `0`/`1`，`CAST(.. AS SIGNED)` 改成 `AS BIGINT`；
/// - 列清单里没有 `id` 的 `INSERT INTO t (..) VALUES (..)[, (..)]` 补上 `id = nextval('t_seq')`
///   （同应用的主键序列）并追加 `RETURNING id`，第二个返回值为 `true`。
///
/// 字符串字面量里的内容不改。
pub fn dialect(backend: DbBackend, sql: &str) -> (String, bool) {
    if backend != DbBackend::Postgres {
        return (sql.to_owned(), false);
    }
    let mut out = String::with_capacity(sql.len() + 16);
    let mut index = 0;
    let mut in_string = false;
    let mut placeholder = 0;
    let chars: Vec<char> = sql.chars().collect();
    while index < chars.len() {
        let c = chars[index];
        if in_string {
            out.push(c);
            if c == '\'' {
                if chars.get(index + 1) == Some(&'\'') {
                    out.push('\'');
                    index += 1;
                } else {
                    in_string = false;
                }
            }
        } else if c == 'b'
            && chars.get(index + 1) == Some(&'\'')
            && matches!(chars.get(index + 2), Some('0' | '1'))
            && chars.get(index + 3) == Some(&'\'')
            && !chars
                .get(index.wrapping_sub(1))
                .is_some_and(|prev| prev.is_alphanumeric() || *prev == '_')
        {
            out.push(chars[index + 2]);
            index += 3;
        } else if c == '\'' {
            in_string = true;
            out.push(c);
        } else if c == '`' {
            out.push('"');
        } else if c == '?' {
            placeholder += 1;
            out.push_str(&format!("${placeholder}"));
        } else {
            out.push(c);
        }
        index += 1;
    }
    let out = out.replace(" AS SIGNED)", " AS BIGINT)");
    match add_sequence_id(&out) {
        Some(sql) => (sql, true),
        None => (out, false),
    }
}

/// `INSERT INTO t (cols) VALUES (..), (..)` 且 cols 不含 `id` 时补主键并 `RETURNING id`。
fn add_sequence_id(sql: &str) -> Option<String> {
    let trimmed = sql.trim_start();
    let upper = trimmed.to_ascii_uppercase();
    let rest = upper.strip_prefix("INSERT INTO ")?;
    let table_len = rest.find([' ', '('])?;
    let table = trimmed["INSERT INTO ".len().."INSERT INTO ".len() + table_len]
        .trim_matches('"')
        .to_owned();
    let open = trimmed.find('(')?;
    let close = open + trimmed[open..].find(')')?;
    let columns = &trimmed[open + 1..close];
    if columns
        .split(',')
        .any(|column| column.trim().trim_matches('"').eq_ignore_ascii_case("id"))
    {
        return None;
    }
    let after = &trimmed[close + 1..];
    let values_at = after.to_ascii_uppercase().find("VALUES")?;
    if !after[..values_at].trim().is_empty() || upper.contains(" RETURNING ") {
        return None;
    }
    let tuples = &after[values_at + "VALUES".len()..];
    // 逐个顶层元组前插入 nextval
    let mut rewritten = String::new();
    let mut depth = 0;
    let mut in_string = false;
    for c in tuples.chars() {
        if in_string {
            in_string = c != '\'';
            rewritten.push(c);
            continue;
        }
        match c {
            '\'' => {
                in_string = true;
                rewritten.push(c);
            }
            '(' => {
                rewritten.push(c);
                if depth == 0 {
                    rewritten.push_str(&format!("nextval('{table}_seq'), "));
                }
                depth += 1;
            }
            ')' => {
                depth -= 1;
                rewritten.push(c);
            }
            _ => rewritten.push(c),
        }
    }
    let rewritten = rewritten.trim_end().trim_end_matches(';');
    Some(format!(
        "{} (id, {columns}) VALUES{rewritten} RETURNING id",
        trimmed[..open].trim_end()
    ))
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
            vec![
                format!("{}-{suffix}", self.tag).into(),
                status.into(),
                // 按日期时间绑定：PostgreSQL 不把 text 参数隐式转成 timestamp
                chrono::NaiveDateTime::parse_from_str(expire, "%Y-%m-%d %H:%M:%S")
                    .expect("过期时间格式为 yyyy-MM-dd HH:mm:ss")
                    .into(),
            ],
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
        Self::cleanup_tenant_rows(db, &tenants).await;
        execute(
            db,
            "DELETE FROM system_tenant WHERE name LIKE ?",
            vec![pattern.into()],
        )
        .await;
    }

    /// 只删除给定编号、且名称属于本 fixture 的租户及其下的数据，不按名称前缀扫描其它租户。
    pub async fn cleanup_tenants(&self, db: &DatabaseConnection, tenant_ids: &[i64]) {
        let mut owned = Vec::new();
        for &tenant_id in tenant_ids {
            let name = query(
                db,
                "SELECT name FROM system_tenant WHERE id = ?",
                vec![tenant_id.into()],
            )
            .await
            .first()
            .map(|row| row.try_get::<String>("", "name").unwrap());
            if let Some(name) = name {
                assert!(
                    name.starts_with(&format!("{}-", self.tag)),
                    "租户 {tenant_id} 不属于本 fixture：{name}"
                );
                owned.push(tenant_id);
            }
        }
        Self::cleanup_tenant_rows(db, &owned).await;
        for tenant_id in owned {
            execute(
                db,
                "DELETE FROM system_tenant WHERE id = ?",
                vec![tenant_id.into()],
            )
            .await;
        }
    }

    async fn cleanup_tenant_rows(db: &DatabaseConnection, tenants: &[i64]) {
        for &tenant_id in tenants {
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
    }
}
