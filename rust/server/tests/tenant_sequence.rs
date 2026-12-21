//! 原样导入根 SQL 后的第一次创建租户，以及部署脚本 `rust/deploy/postgresql-after-import.sql`。
//!
//! PostgreSQL 的 `system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为 167～172 的「租户管理员」
//! 角色：不执行部署脚本时，首次经接口创建租户取到 167，报 1_002_002_001 并整体回滚（同 Java）；执行后第一次即可
//! 创建，种子角色不变，脚本重复执行不再改动序列，也不回退已超前的序列。MySQL 的 `AUTO_INCREMENT` 为 173，直接
//! 验证第一次创建与种子角色不变。
//!
//! 本文件只有一个用例：它把租户序列摆回原样导入时的状态，不能与其它建租户的用例并发（各测试二进制依次运行）。

mod common;

use axum::http::Method;
use common::{AFTER_IMPORT_SQL, Fixture, SEED_ADMIN, SEED_TENANT_ID, TestApp, query};
use sea_orm::{ConnectionTrait, DatabaseConnection};
use serde_json::{Value as Json, json};

const TENANT_SEQUENCE: &str = "system_tenant_seq";
const TOKEN_SEQUENCE: &str = "system_oauth2_access_token_seq";

async fn admin_token(app: &TestApp) -> String {
    let tenant = SEED_TENANT_ID.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": SEED_ADMIN.0, "password": SEED_ADMIN.1}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap())
}

async fn create_tenant(app: &TestApp, auth: &str, name: &str, username: &str) -> Json {
    let tenant = SEED_TENANT_ID.to_string();
    app.send(
        Method::POST,
        "/admin-api/system/tenant/create",
        &[("tenant-id", tenant.as_str()), ("Authorization", auth)],
        Some(&json!({
            "name": name,
            "contactName": "rust-it",
            "status": 0,
            "websites": [],
            "packageId": 111,
            "expireTime": 4_102_416_000_000_i64,
            "accountCount": 10,
            "username": username,
            "password": "pass1234",
        })),
    )
    .await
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

/// 种子里租户 167～172 的角色，逐列拼成文本比较（含逻辑删除与更新时间）。
async fn seeded_roles(db: &DatabaseConnection) -> Vec<String> {
    query(
        db,
        "SELECT id, tenant_id, name, code, status, CAST(deleted AS SIGNED) AS deleted, updater, update_time \
         FROM system_role WHERE tenant_id BETWEEN 167 AND 172 ORDER BY id",
        vec![],
    )
    .await
    .iter()
    .map(|row| {
        format!(
            "{:?}|{:?}|{}|{}|{:?}|{:?}|{:?}|{:?}",
            common::get_int(row, "id"),
            common::get_int(row, "tenant_id"),
            row.try_get::<String>("", "name").unwrap(),
            row.try_get::<String>("", "code").unwrap(),
            common::get_int(row, "status"),
            common::get_int(row, "deleted"),
            row.try_get::<Option<String>>("", "updater").unwrap(),
            row.try_get::<chrono::NaiveDateTime>("", "update_time").unwrap(),
        )
    })
    .collect()
}

async fn count(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(db, sql, values).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

async fn run_script(db: &DatabaseConnection) {
    db.execute_unprepared(AFTER_IMPORT_SQL)
        .await
        .expect("执行部署脚本失败");
}

/// 现场生成的占位口令（不是真实凭据），只用于本用例的临时账号。
fn synthetic_password() -> String {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    format!("{nanos:032x}")
}

const DEPLOYER: &str = "rust_it_seq_deployer";
const PROBE_TABLE: &str = "rust_it_tenant_probe";

async fn drop_deployer(db: &DatabaseConnection) {
    db.execute_unprepared(&format!(
        "DROP TABLE IF EXISTS {PROBE_TABLE}; \
         DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{DEPLOYER}') THEN \
         EXECUTE 'DROP OWNED BY {DEPLOYER}'; EXECUTE 'DROP ROLE {DEPLOYER}'; END IF; END $$"
    ))
    .await
    .expect("清理临时部署账号失败");
}

/// 部署账号能读全部业务表、对两条序列有 SELECT 与 UPDATE，唯独读不到一张自定义表（整表或 `tenant_id` 列）。
/// `information_schema` 不列出这张表，旧脚本会静默跳过它、核对也通过；现版从 `pg_catalog` 取候选，取最大编号时
/// 报 permission denied。授权后脚本把租户序列推到这张表的最大编号；序列被推回时末尾核对报错。
async fn restricted_deployer(db: &DatabaseConnection, tenant: i64) {
    drop_deployer(db).await;
    let used = tenant + 1000;
    let password = synthetic_password();
    let schema: String = query(db, "SELECT CAST(current_schema() AS text) AS s", vec![]).await[0]
        .try_get("", "s")
        .unwrap();
    db.execute_unprepared(&format!(
        "CREATE TABLE {PROBE_TABLE} (id bigint PRIMARY KEY, tenant_id bigint NOT NULL); \
         INSERT INTO {PROBE_TABLE} VALUES (1, {used}); \
         CREATE ROLE {DEPLOYER} LOGIN PASSWORD '{password}'; \
         GRANT USAGE ON SCHEMA \"{schema}\" TO {DEPLOYER}; \
         GRANT SELECT ON ALL TABLES IN SCHEMA \"{schema}\" TO {DEPLOYER}; \
         REVOKE SELECT ON {PROBE_TABLE} FROM {DEPLOYER}; \
         GRANT SELECT, UPDATE ON SEQUENCE {TENANT_SEQUENCE}, {TOKEN_SEQUENCE} TO {DEPLOYER}"
    ))
    .await
    .expect("建临时部署账号失败");
    let url = std::env::var(common::DATABASE_URL_ENV).unwrap();
    let (scheme, rest) = url.split_once("://").unwrap();
    let (_, host) = rest.rsplit_once('@').unwrap();
    let deployer =
        yudao_framework::db::connect(&format!("{scheme}://{DEPLOYER}:{password}@{host}"))
            .await
            .expect("临时部署账号连接失败");
    let before = sequence_state(db, TENANT_SEQUENCE).await;

    let denied = deployer.execute_unprepared(AFTER_IMPORT_SQL).await;
    let message = format!("{denied:?}");
    assert!(
        message.contains("permission denied") && message.contains(PROBE_TABLE),
        "整表无 SELECT 应报错：{message}"
    );
    assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, before);

    db.execute_unprepared(&format!("GRANT SELECT (id) ON {PROBE_TABLE} TO {DEPLOYER}"))
        .await
        .unwrap();
    let denied = deployer.execute_unprepared(AFTER_IMPORT_SQL).await;
    let message = format!("{denied:?}");
    assert!(
        message.contains("permission denied") && message.contains(PROBE_TABLE),
        "只授非 tenant_id 列时应报错：{message}"
    );
    assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, before);

    db.execute_unprepared(&format!("GRANT SELECT ON {PROBE_TABLE} TO {DEPLOYER}"))
        .await
        .unwrap();
    deployer
        .execute_unprepared(AFTER_IMPORT_SQL)
        .await
        .expect("授权后执行部署脚本失败");
    assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, (used, true));

    // 末尾核对单独执行：序列被推回到已用编号之下时报错
    let check = &AFTER_IMPORT_SQL[AFTER_IMPORT_SQL
        .find("-- 核对")
        .expect("部署脚本应有核对段")..];
    query(
        db,
        &format!("SELECT setval('{TENANT_SEQUENCE}', 10) AS n"),
        vec![],
    )
    .await;
    let behind = deployer.execute_unprepared(check).await;
    let message = format!("{behind:?}");
    assert!(
        message.contains("system_tenant_seq 的下一个值 11 不大于已用的租户编号"),
        "核对应报错：{message}"
    );
    deployer
        .execute_unprepared(AFTER_IMPORT_SQL)
        .await
        .expect("重新执行部署脚本失败");
    assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, (used, true));

    // 行级安全：更大的租户编号藏在策略后面，部署账号有 SELECT 也只读到策略允许的行。脚本报错、两条序列都不动，
    // 策略保持启用；表的所有者（未 FORCE）不受策略限制，照常前移
    let hidden = used + 500;
    db.execute_unprepared(&format!(
        "INSERT INTO {PROBE_TABLE} VALUES (2, {hidden}); \
         ALTER TABLE {PROBE_TABLE} ENABLE ROW LEVEL SECURITY; \
         CREATE POLICY rust_it_visible ON {PROBE_TABLE} FOR SELECT TO {DEPLOYER} USING (tenant_id <= {used})"
    ))
    .await
    .expect("建行级安全策略失败");
    let token_before = sequence_state(db, TOKEN_SEQUENCE).await;
    for script in [AFTER_IMPORT_SQL, check] {
        let denied = deployer.execute_unprepared(script).await;
        let message = format!("{denied:?}");
        assert!(
            message.contains("行级安全策略对当前账号生效") && message.contains(PROBE_TABLE),
            "策略隐藏行时应报错：{message}"
        );
        assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, (used, true));
        assert_eq!(sequence_state(db, TOKEN_SEQUENCE).await, token_before);
    }
    assert_eq!(
        count(
            db,
            "SELECT COUNT(*) FROM pg_class WHERE relname = ? AND relrowsecurity",
            vec![PROBE_TABLE.into()]
        )
        .await,
        1,
        "脚本不应关闭行级安全"
    );
    run_script(db).await;
    assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, (hidden, true));

    // 缺令牌序列 UPDATE：租户序列与令牌序列都要前移时，报错且两条都不动（不会只推进租户序列）；补权限后
    // 连续执行两次，结果相同
    let tenant_used = hidden + 200;
    db.execute_unprepared(&format!(
        "DROP POLICY rust_it_visible ON {PROBE_TABLE}; \
         ALTER TABLE {PROBE_TABLE} DISABLE ROW LEVEL SECURITY; \
         INSERT INTO {PROBE_TABLE} VALUES (3, {tenant_used}); \
         REVOKE UPDATE ON SEQUENCE {TOKEN_SEQUENCE} FROM {DEPLOYER}"
    ))
    .await
    .expect("撤回令牌序列 UPDATE 失败");
    let token_used = count(
        db,
        "SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token), \
         (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token))",
        vec![],
    )
    .await;
    assert!(token_used >= 1, "登录后应有令牌：{token_used}");
    query(
        db,
        &format!("SELECT setval('{TOKEN_SEQUENCE}', {token_used}, false) AS n"),
        vec![],
    )
    .await;
    let denied = deployer.execute_unprepared(AFTER_IMPORT_SQL).await;
    let message = format!("{denied:?}");
    assert!(
        message.contains("没有 UPDATE 权限") && message.contains(TOKEN_SEQUENCE),
        "缺令牌序列 UPDATE 时应报错：{message}"
    );
    assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, (hidden, true));
    assert_eq!(
        sequence_state(db, TOKEN_SEQUENCE).await,
        (token_used, false)
    );
    db.execute_unprepared(&format!(
        "GRANT UPDATE ON SEQUENCE {TOKEN_SEQUENCE} TO {DEPLOYER}"
    ))
    .await
    .unwrap();
    for _ in 0..2 {
        deployer
            .execute_unprepared(AFTER_IMPORT_SQL)
            .await
            .expect("补权限后执行部署脚本失败");
        assert_eq!(
            sequence_state(db, TENANT_SEQUENCE).await,
            (tenant_used, true)
        );
        assert_eq!(sequence_state(db, TOKEN_SEQUENCE).await, (token_used, true));
    }
    deployer.close().await.unwrap();
    drop_deployer(db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 或 PostgreSQL 与 Redis"]
async fn tenant_sequence_after_import() {
    let app = TestApp::new().await;
    let db = &app.db;
    let postgres = common::is_postgres(db);
    let fixture = Fixture::new("tenant-seq");
    fixture.cleanup(db).await;
    let roles_before = seeded_roles(db).await;
    assert!(!roles_before.is_empty(), "种子应有租户 167～172 的角色");
    let auth = admin_token(&app).await;

    if postgres {
        // 1. 原样导入的状态：序列下一个值 167（测试进程连接时已按部署步骤执行过脚本，这里摆回去）
        assert_eq!(
            count(
                db,
                "SELECT COUNT(*) FROM system_tenant WHERE id >= 167 AND id <= 172",
                vec![]
            )
            .await,
            0,
            "专用测试库里租户 167～172 不应存在"
        );
        query(
            db,
            &format!("SELECT setval('{TENANT_SEQUENCE}', 167, false) AS n"),
            vec![],
        )
        .await;
        yudao_server::check_schema(db)
            .await
            .expect("租户序列落后只记警告，照常启动");
        let failed = create_tenant(&app, &auth, "rust-it-tenant-seq-raw", "rusttenantseqraw").await;
        assert_eq!(failed["code"], 1_002_002_001, "{failed}");
        assert_eq!(
            failed["msg"], "已经存在名为【租户管理员】的角色",
            "{failed}"
        );
        assert_eq!(
            count(
                db,
                "SELECT COUNT(*) FROM system_tenant WHERE name LIKE 'rust-it-tenant-seq%'",
                vec![]
            )
            .await,
            0
        );
        assert_eq!(
            count(
                db,
                "SELECT COUNT(*) FROM system_users WHERE username = 'rusttenantseqraw'",
                vec![]
            )
            .await,
            0
        );
        assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, (167, true));

        // 2. 执行部署脚本：序列推到已用的最大租户编号（含种子角色的 172）
        run_script(db).await;
        let (last, called) = sequence_state(db, TENANT_SEQUENCE).await;
        assert!(called && last >= 172, "({last}, {called})");
    }

    // 3. 第一次创建即成功，编号越过种子角色的租户编号
    let created = create_tenant(&app, &auth, "rust-it-tenant-seq-a", "rusttenantseqa").await;
    assert_eq!(created["code"], 0, "{created}");
    let tenant = created["data"].as_i64().unwrap();
    assert!(tenant > 172, "{tenant}");
    assert_eq!(seeded_roles(db).await, roles_before, "种子角色应保持不变");
    assert_eq!(
        count(
            db,
            "SELECT COUNT(*) FROM system_role WHERE tenant_id = ? AND code = 'tenant_admin'",
            vec![tenant.into()]
        )
        .await,
        1
    );

    if postgres {
        // 4. 重复执行：序列已越过已用编号，不再改动
        let tenant_state = sequence_state(db, TENANT_SEQUENCE).await;
        let token_state = sequence_state(db, TOKEN_SEQUENCE).await;
        assert_eq!(tenant_state, (tenant, true));
        run_script(db).await;
        assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, tenant_state);
        assert_eq!(sequence_state(db, TOKEN_SEQUENCE).await, token_state);

        // 5. 序列已超前（如其它实例取过号）时不回退
        let ahead = tenant + 50;
        query(
            db,
            &format!("SELECT setval('{TENANT_SEQUENCE}', {ahead}) AS n"),
            vec![],
        )
        .await;
        let token_ahead = token_state.0 + 50;
        query(
            db,
            &format!("SELECT setval('{TOKEN_SEQUENCE}', {token_ahead}) AS n"),
            vec![],
        )
        .await;
        run_script(db).await;
        assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, (ahead, true));
        assert_eq!(
            sequence_state(db, TOKEN_SEQUENCE).await,
            (token_ahead, true)
        );
        let next = create_tenant(&app, &auth, "rust-it-tenant-seq-b", "rusttenantseqb").await;
        assert_eq!(next["code"], 0, "{next}");
        assert_eq!(next["data"].as_i64(), Some(ahead + 1), "{next}");

        // 6. 当前 schema 的分区归外部根表管理，不能通过扫描本地父表读到；校准必须在任何写入前报错。
        db.execute_unprepared(
            "CREATE SCHEMA rust_seq_external; \
             CREATE TABLE rust_seq_external.orders (tenant_id bigint) PARTITION BY LIST (tenant_id); \
             CREATE TABLE rust_seq_local PARTITION OF rust_seq_external.orders DEFAULT; \
             INSERT INTO rust_seq_local VALUES (987654321)",
        )
        .await
        .unwrap();
        let tenant_state = sequence_state(db, TENANT_SEQUENCE).await;
        let token_state = sequence_state(db, TOKEN_SEQUENCE).await;
        let error = db.execute_unprepared(AFTER_IMPORT_SQL).await.unwrap_err();
        assert!(
            error.to_string().contains("rust_seq_external.orders"),
            "{error}"
        );
        assert_eq!(sequence_state(db, TENANT_SEQUENCE).await, tenant_state);
        assert_eq!(sequence_state(db, TOKEN_SEQUENCE).await, token_state);
        db.execute_unprepared("DROP TABLE rust_seq_external.orders; DROP SCHEMA rust_seq_external")
            .await
            .unwrap();

        // 7. 受限的部署账号读不到某张带 tenant_id 的自定义表：报错退出，不静默跳过
        restricted_deployer(db, ahead + 1).await;
    }
    assert_eq!(seeded_roles(db).await, roles_before, "种子角色应保持不变");
    fixture.cleanup(db).await;
}
