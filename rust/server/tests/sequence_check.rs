//! PostgreSQL 启动时的序列只读检查（`yudao_framework::db::check_sequences`）：
//!
//! - 只授予业务表读写与序列 `USAGE`（`nextval` 所需的最小权限）的账号能取号，也能通过启动检查，并照样报出
//!   共用令牌序列落后于已用主键；
//! - 其它实例照常签发令牌期间反复启动检查不误报（先读各表最大主键、再读序列）；
//! - 落后时的提示指向部署脚本，执行后检查通过，序列不回退；
//! - 回退到旧版本前的脚本把旧刷新令牌序列推过刷新令牌表的最大编号，可重复执行、不回退。
//!
//! 令牌行都是本用例合成的占位值（不是真实令牌），写在现场创建的租户下，结束时随租户删除；临时账号的口令也是
//! 现场生成的占位值，结束时删除账号。MySQL 用自增列，不检查序列，用例直接返回。本文件只有一个用例：它会让共用
//! 序列暂时落后，不能与其它签发令牌的用例并发（各测试二进制依次运行）。

mod common;

use std::sync::atomic::{AtomicU32, Ordering};

use common::{AFTER_IMPORT_SQL, DATABASE_URL_ENV, Fixture, TestApp, query};
use sea_orm::{ConnectionTrait, DatabaseConnection};

const TOKEN_SEQUENCE: &str = "system_oauth2_access_token_seq";
const REFRESH_SEQUENCE: &str = "system_oauth2_refresh_token_seq";
const READER: &str = "rust_it_seq_minimal";
/// 回退到旧版本前执行的脚本，原样取自 `rust/deploy`。
const BEFORE_ROLLBACK_SQL: &str = include_str!("../../deploy/postgresql-before-rollback.sql");

fn synthetic_hex() -> String {
    static COUNTER: AtomicU32 = AtomicU32::new(0);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    format!(
        "{:032x}",
        (nanos << 16) ^ u128::from(COUNTER.fetch_add(1, Ordering::Relaxed))
    )
}

/// 按 Java `createAccessToken` 的写法签发一组合成令牌：先刷新令牌、再访问令牌，都取共用序列。
async fn issue(db: &DatabaseConnection, tenant: i64, user: i64) {
    let refresh = synthetic_hex();
    let now = yudao_framework::common::util::time::now();
    let expires = now + chrono::Duration::days(1);
    query(
        db,
        "INSERT INTO system_oauth2_refresh_token \
         (id, user_id, refresh_token, user_type, client_id, expires_time, create_time, update_time, tenant_id) \
         VALUES (nextval('system_oauth2_access_token_seq'), ?, ?, 2, 'default', ?, ?, ?, ?) RETURNING id",
        vec![
            user.into(),
            refresh.clone().into(),
            expires.into(),
            now.into(),
            now.into(),
            tenant.into(),
        ],
    )
    .await;
    query(
        db,
        "INSERT INTO system_oauth2_access_token \
         (id, user_id, user_type, user_info, access_token, refresh_token, client_id, expires_time, create_time, update_time, tenant_id) \
         VALUES (nextval('system_oauth2_access_token_seq'), ?, 2, '{}', ?, ?, 'default', ?, ?, ?, ?) RETURNING id",
        vec![
            user.into(),
            synthetic_hex().into(),
            refresh.into(),
            expires.into(),
            now.into(),
            now.into(),
            tenant.into(),
        ],
    )
    .await;
}

/// 序列的 `(last_value, is_called)`。
async fn sequence_state(db: &DatabaseConnection, sequence: &str) -> (i64, bool) {
    let rows = query(
        db,
        &format!("SELECT last_value, is_called FROM {sequence}"),
        vec![],
    )
    .await;
    (
        common::get_int(&rows[0], "last_value").unwrap(),
        rows[0].try_get::<bool>("", "is_called").unwrap(),
    )
}

async fn drop_reader(db: &DatabaseConnection) {
    db.execute_unprepared(&format!(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{READER}') THEN \
         EXECUTE 'DROP OWNED BY {READER}'; EXECUTE 'DROP ROLE {READER}'; END IF; END $$"
    ))
    .await
    .expect("删除临时账号失败");
}

/// 建只授予业务表读写与序列 `USAGE` 的临时账号，返回它的连接。
async fn connect_minimal(db: &DatabaseConnection) -> DatabaseConnection {
    drop_reader(db).await;
    let password = synthetic_hex();
    let schema: String = query(db, "SELECT CAST(current_schema() AS text) AS s", vec![]).await[0]
        .try_get("", "s")
        .unwrap();
    db.execute_unprepared(&format!(
        "CREATE ROLE {READER} LOGIN PASSWORD '{password}'; \
         GRANT USAGE ON SCHEMA \"{schema}\" TO {READER}; \
         GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA \"{schema}\" TO {READER}; \
         GRANT USAGE ON ALL SEQUENCES IN SCHEMA \"{schema}\" TO {READER}"
    ))
    .await
    .expect("建临时账号失败");
    let url = std::env::var(DATABASE_URL_ENV).unwrap();
    let (scheme, rest) = url.split_once("://").unwrap();
    let (_, host) = rest.rsplit_once('@').unwrap();
    yudao_framework::db::connect(&format!("{scheme}://{READER}:{password}@{host}"))
        .await
        .expect("临时账号连接失败")
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 PostgreSQL 与 Redis（MySQL 下直接返回）"]
async fn sequence_check_with_minimal_privilege_and_concurrent_issuance() {
    let app = TestApp::new().await;
    let db = &app.db;
    if !common::is_postgres(db) {
        return;
    }
    let fixture = Fixture::new("seq-check");
    fixture.cleanup(db).await;
    let tenant = fixture.tenant(db, "a", 0, "2099-01-01 00:00:00").await;
    let user = fixture
        .user(db, tenant, "rustseqcheck", "pass1234", 0)
        .await;
    let minimal = connect_minimal(db).await;

    // 1. 最小权限账号：没有序列的 SELECT 权限，照样能取号签发，启动检查通过
    let selectable = query(
        &minimal,
        &format!("SELECT has_sequence_privilege('{TOKEN_SEQUENCE}', 'SELECT') AS p"),
        vec![],
    )
    .await[0]
        .try_get::<bool>("", "p")
        .unwrap();
    assert!(!selectable, "临时账号不应有序列的 SELECT 权限");
    issue(&minimal, tenant, user).await;
    yudao_server::check_schema(&minimal)
        .await
        .expect("只有 USAGE 权限的账号应通过启动检查");

    // 2. 其它实例照常签发期间反复启动检查：每次都应通过
    let writer = {
        let db = db.clone();
        tokio::spawn(async move {
            for _ in 0..300 {
                issue(&db, tenant, user).await;
            }
        })
    };
    let mut checks = 0;
    while !writer.is_finished() {
        for conn in [&minimal, db] {
            yudao_server::check_schema(conn)
                .await
                .expect("签发期间的启动检查不应误报");
            checks += 1;
        }
    }
    writer.await.unwrap();
    assert!(checks >= 2, "{checks}");
    eprintln!("签发 300 组令牌期间启动检查 {checks} 次，全部通过");

    // 3. 早先按表名序列写入的刷新令牌主键越过共用序列：最小权限账号同样报出，提示部署脚本
    let (last, _) = sequence_state(db, TOKEN_SEQUENCE).await;
    let ahead = last + 10;
    query(
        db,
        "INSERT INTO system_oauth2_refresh_token \
         (id, user_id, refresh_token, user_type, client_id, expires_time, create_time, update_time, tenant_id) \
         VALUES (?, ?, ?, 2, 'default', ?, ?, ?, ?) RETURNING id",
        vec![
            ahead.into(),
            user.into(),
            synthetic_hex().into(),
            yudao_framework::common::util::time::now().into(),
            yudao_framework::common::util::time::now().into(),
            yudao_framework::common::util::time::now().into(),
            tenant.into(),
        ],
    )
    .await;
    for conn in [&minimal, db] {
        let error = yudao_server::check_schema(conn)
            .await
            .expect_err("共用序列落后于刷新令牌主键时启动检查应失败")
            .to_string();
        assert!(
            error.contains(&format!(
                "system_oauth2_refresh_token.id 已用的编号 {ahead}"
            )) && error.contains(yudao_framework::db::AFTER_IMPORT_SCRIPT)
                && error.contains("不会回退当前值")
                && error.contains("停掉所有从该序列取号的程序"),
            "{error}"
        );
    }
    db.execute_unprepared(AFTER_IMPORT_SQL).await.unwrap();
    assert_eq!(sequence_state(db, TOKEN_SEQUENCE).await, (ahead, true));
    yudao_server::check_schema(&minimal)
        .await
        .expect("执行部署脚本后启动检查应通过");

    // 4. 最小权限账号读不到 `is_called` 为假的序列（原样导入的租户序列）：记警告、照常启动
    let tenant_state = sequence_state(db, "system_tenant_seq").await;
    query(
        db,
        "SELECT setval('system_tenant_seq', 167, false) AS n",
        vec![],
    )
    .await;
    let result = yudao_server::check_schema(&minimal).await;
    query(
        db,
        &format!(
            "SELECT setval('system_tenant_seq', {}, {}) AS n",
            tenant_state.0, tenant_state.1
        ),
        vec![],
    )
    .await;
    result.expect("读不到序列状态时只记警告");

    // 5. 回退到按表名取刷新令牌序列的旧版本之前：旧序列推过刷新令牌表的最大编号，重复执行、已超前时都不改
    let max_refresh = common::get_int(
        &query(
            db,
            "SELECT MAX(id) AS m FROM system_oauth2_refresh_token",
            vec![],
        )
        .await[0],
        "m",
    )
    .unwrap();
    db.execute_unprepared(BEFORE_ROLLBACK_SQL).await.unwrap();
    let rolled = sequence_state(db, REFRESH_SEQUENCE).await;
    assert!(
        rolled.1 && rolled.0 >= max_refresh,
        "{rolled:?} {max_refresh}"
    );
    db.execute_unprepared(BEFORE_ROLLBACK_SQL).await.unwrap();
    assert_eq!(sequence_state(db, REFRESH_SEQUENCE).await, rolled);
    query(
        db,
        &format!(
            "SELECT setval('{REFRESH_SEQUENCE}', {}) AS n",
            rolled.0 + 20
        ),
        vec![],
    )
    .await;
    db.execute_unprepared(BEFORE_ROLLBACK_SQL).await.unwrap();
    assert_eq!(
        sequence_state(db, REFRESH_SEQUENCE).await,
        (rolled.0 + 20, true)
    );

    minimal.close().await.unwrap();
    drop_reader(db).await;
    fixture.cleanup(db).await;
}
