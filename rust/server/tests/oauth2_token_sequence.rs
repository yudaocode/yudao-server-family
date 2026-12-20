//! 令牌主键：PostgreSQL 下刷新令牌与访问令牌都从 `system_oauth2_access_token_seq` 取主键（Java 9be291b8
//! 两个 DO 的 `@KeySequence`），与 Java 交替使用同一个库时互不冲突；早先 Rust 按表名从
//! `system_oauth2_refresh_token_seq` 写入的刷新令牌由启动检查报出，按提示执行部署脚本后照常签发。MySQL 用
//! 各表的自增列，同一组断言验证签发、刷新与回滚。
//!
//! 令牌行都是本用例合成的占位值（不是真实令牌），写在现场创建的租户下，结束时随租户删除。

mod common;

use std::sync::atomic::{AtomicU32, Ordering};

use axum::http::Method;
use common::{Fixture, TestApp, execute, query};
use sea_orm::{ConnectionTrait, DatabaseConnection};
use serde_json::{Value as Json, json};

const SHARED_SEQUENCE: &str = "system_oauth2_access_token_seq";
const REFRESH_SEQUENCE: &str = "system_oauth2_refresh_token_seq";
const FAIL_TRIGGER: &str = "rust_it_token_seq_fail";

/// 32 位十六进制的合成令牌，本进程内不重复。
fn synthetic_token() -> String {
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

fn tomorrow() -> chrono::NaiveDateTime {
    yudao_framework::common::util::time::now() + chrono::Duration::days(1)
}

/// 一组令牌行：`(刷新令牌主键, 访问令牌主键, 刷新令牌值)`。
type Issued = (i64, i64, String);

/// 按 Java `createAccessToken` 的写法合成一组令牌：先刷新令牌再访问令牌；PostgreSQL 下两者都取共用序列。
async fn java_issue(db: &DatabaseConnection, tenant: i64, user: i64) -> Issued {
    let refresh_token = synthetic_token();
    let refresh_id = insert_row(
        db,
        "INSERT INTO system_oauth2_refresh_token \
         (id, user_id, refresh_token, user_type, client_id, expires_time, create_time, update_time, tenant_id) \
         VALUES (nextval('system_oauth2_access_token_seq'), ?, ?, 2, 'default', ?, ?, ?, ?)",
        vec![
            user.into(),
            refresh_token.clone().into(),
            tomorrow().into(),
            yudao_framework::common::util::time::now().into(),
            yudao_framework::common::util::time::now().into(),
            tenant.into(),
        ],
    )
    .await;
    let access_id = insert_row(
        db,
        "INSERT INTO system_oauth2_access_token \
         (id, user_id, user_type, user_info, access_token, refresh_token, client_id, expires_time, create_time, update_time, tenant_id) \
         VALUES (nextval('system_oauth2_access_token_seq'), ?, 2, '{\"nickname\":\"rust-it\"}', ?, ?, 'default', ?, ?, ?, ?)",
        vec![
            user.into(),
            synthetic_token().into(),
            refresh_token.clone().into(),
            tomorrow().into(),
            yudao_framework::common::util::time::now().into(),
            yudao_framework::common::util::time::now().into(),
            tenant.into(),
        ],
    )
    .await;
    (refresh_id, access_id, refresh_token)
}

/// 插入一行并返回主键：PostgreSQL 用语句里的 `nextval(..)`（或显式值）并 `RETURNING id`；MySQL 去掉
/// `id` 列交给自增。
async fn insert_row(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    if common::is_postgres(db) {
        let rows = query(db, &format!("{sql} RETURNING id"), values).await;
        return common::get_int(&rows[0], "id").unwrap();
    }
    let sql = sql.replacen("(id, ", "(", 1).replacen(
        "VALUES (nextval('system_oauth2_access_token_seq'), ",
        "VALUES (",
        1,
    );
    i64::try_from(execute(db, &sql, values).await.last_insert_id()).unwrap()
}

/// PostgreSQL 序列的下一个值（不推进序列）。
async fn next_value(db: &DatabaseConnection, sequence: &str) -> i64 {
    let rows = query(
        db,
        &format!(
            "SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END AS n FROM {sequence}"
        ),
        vec![],
    )
    .await;
    common::get_int(&rows[0], "n").unwrap()
}

async fn login(app: &TestApp, tenant: i64, username: &str) -> Json {
    let header = tenant.to_string();
    app.post_json(
        "/admin-api/system/auth/login",
        &[("tenant-id", header.as_str())],
        &json!({"username": username, "password": "pass1234"}),
    )
    .await
}

async fn refresh(app: &TestApp, tenant: i64, refresh_token: &str) -> Json {
    let header = tenant.to_string();
    app.send(
        Method::POST,
        &format!("/admin-api/system/auth/refresh-token?refreshToken={refresh_token}"),
        &[("tenant-id", header.as_str())],
        None,
    )
    .await
}

/// 按令牌值查刷新令牌主键。
async fn refresh_id(db: &DatabaseConnection, refresh_token: &str) -> Option<i64> {
    query(
        db,
        "SELECT id FROM system_oauth2_refresh_token WHERE refresh_token = ? AND deleted = 0",
        vec![refresh_token.into()],
    )
    .await
    .first()
    .and_then(|row| common::get_int(row, "id"))
}

/// 按令牌值查访问令牌主键与所属刷新令牌。
async fn access_row(db: &DatabaseConnection, access_token: &str) -> (i64, String) {
    let rows = query(
        db,
        "SELECT id, refresh_token FROM system_oauth2_access_token WHERE access_token = ? AND deleted = 0",
        vec![access_token.into()],
    )
    .await;
    (
        common::get_int(&rows[0], "id").unwrap(),
        rows[0].try_get::<String>("", "refresh_token").unwrap(),
    )
}

/// 合成行原样保留：主键与令牌值都没变。
async fn assert_kept(db: &DatabaseConnection, issued: &Issued) {
    assert_eq!(
        refresh_id(db, &issued.2).await,
        Some(issued.0),
        "合成的刷新令牌行应保留"
    );
    let rows = query(
        db,
        "SELECT COUNT(*) AS n FROM system_oauth2_access_token WHERE id = ? AND refresh_token = ?",
        vec![issued.1.into(), issued.2.clone().into()],
    )
    .await;
    assert_eq!(
        common::get_int(&rows[0], "n"),
        Some(1),
        "合成的访问令牌行应保留"
    );
}

async fn count_tokens(db: &DatabaseConnection, table: &str, user: i64) -> i64 {
    let rows = query(
        db,
        &format!("SELECT COUNT(*) AS n FROM {table} WHERE user_id = ?"),
        vec![user.into()],
    )
    .await;
    common::get_int(&rows[0], "n").unwrap()
}

/// 登录成功：返回 `(刷新令牌主键, 访问令牌主键, 刷新令牌值)`，并核对访问令牌挂在这个刷新令牌下。
async fn login_ok(app: &TestApp, tenant: i64, username: &str) -> Issued {
    let body = login(app, tenant, username).await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    let refresh_token = body["data"]["refreshToken"].as_str().unwrap().to_owned();
    let (access_id, owner) =
        access_row(&app.db, body["data"]["accessToken"].as_str().unwrap()).await;
    assert_eq!(owner, refresh_token);
    let refresh_id = refresh_id(&app.db, &refresh_token).await.unwrap();
    (refresh_id, access_id, refresh_token)
}

/// 刷新成功：返回新访问令牌的主键，并核对它挂在原刷新令牌下、刷新令牌行不变。
async fn refresh_ok(app: &TestApp, tenant: i64, issued: &Issued) -> i64 {
    let body = refresh(app, tenant, &issued.2).await;
    assert_eq!(body["code"], 0, "刷新失败: {body}");
    assert_eq!(body["data"]["refreshToken"], issued.2.as_str());
    let (access_id, owner) =
        access_row(&app.db, body["data"]["accessToken"].as_str().unwrap()).await;
    assert_eq!(owner, issued.2);
    assert_eq!(refresh_id(&app.db, &issued.2).await, Some(issued.0));
    access_id
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 或 PostgreSQL 与 Redis"]
async fn token_ids_share_java_sequence() {
    let app = TestApp::new().await;
    let db = &app.db;
    let postgres = common::is_postgres(db);
    let fixture = Fixture::new("tok-seq");
    fixture.cleanup(db).await;
    common::drop_fail_trigger(db, FAIL_TRIGGER, "system_oauth2_access_token").await;
    let tenant = fixture.tenant(db, "a", 0, "2099-01-01 00:00:00").await;
    let user = fixture.user(db, tenant, "rusttokseq", "pass1234", 0).await;
    let other = fixture.user(db, tenant, "rusttokseq2", "pass1234", 0).await;

    // 1. 从 Java 切换过来：Java 写过的令牌行都取自共用序列；把刷新令牌自己的序列摆到下一个值正好撞上
    //    Java 已写的刷新令牌主键（按表名取序列就会主键冲突），确认签发不用它
    let java_first = java_issue(db, tenant, user).await;
    let java_second = java_issue(db, tenant, user).await;
    if postgres {
        query(
            db,
            &format!("SELECT setval('{REFRESH_SEQUENCE}', ?, false) AS n"),
            vec![java_second.0.into()],
        )
        .await;
        assert_eq!(next_value(db, REFRESH_SEQUENCE).await, java_second.0);
    }
    yudao_server::check_schema(db)
        .await
        .expect("Java 写入的令牌主键都来自共用序列，启动检查应通过");
    let shared_before = if postgres {
        next_value(db, SHARED_SEQUENCE).await
    } else {
        0
    };
    let issued = login_ok(&app, tenant, "rusttokseq").await;
    assert!(
        issued.0 > java_second.0 && issued.1 > java_second.1,
        "{issued:?}"
    );
    if postgres {
        // 刷新令牌、访问令牌依次取自共用序列，刷新令牌自己的序列没有推进
        assert_eq!(issued.0, shared_before, "刷新令牌应取共用序列");
        assert_eq!(issued.1, shared_before + 1, "访问令牌紧接着取共用序列");
        assert_eq!(next_value(db, REFRESH_SEQUENCE).await, java_second.0);
    }
    assert_kept(db, &java_first).await;
    assert_kept(db, &java_second).await;

    // 2. 后续刷新：本次登录与 Java 写入的刷新令牌都能刷新，新访问令牌取共用序列
    let refreshed = refresh_ok(&app, tenant, &issued).await;
    assert!(refreshed > issued.1);
    let refreshed_java = refresh_ok(&app, tenant, &java_first).await;
    assert!(refreshed_java > refreshed);
    if postgres {
        assert_eq!(next_value(db, SHARED_SEQUENCE).await, refreshed_java + 1);
    }
    assert_kept(db, &java_second).await;

    // 3. 事务：访问令牌插入失败时刷新令牌一起回滚，之后同一用户照常签发
    common::create_fail_trigger(
        db,
        FAIL_TRIGGER,
        "system_oauth2_access_token",
        "BEFORE INSERT",
        &format!("NEW.user_id = {other}"),
    )
    .await;
    let failed = login(&app, tenant, "rusttokseq2").await;
    common::drop_fail_trigger(db, FAIL_TRIGGER, "system_oauth2_access_token").await;
    assert_eq!(failed["code"], 500, "{failed}");
    for table in ["system_oauth2_refresh_token", "system_oauth2_access_token"] {
        assert_eq!(
            count_tokens(db, table, other).await,
            0,
            "{table} 应随事务回滚"
        );
    }
    let recovered = login_ok(&app, tenant, "rusttokseq2").await;
    assert!(
        recovered.0 > issued.0 && recovered.1 > refreshed_java,
        "{recovered:?}"
    );
    if postgres {
        // 失败的那次已取过的序列值不回收（同 Java），重新签发的两行仍依次取共用序列
        assert!(recovered.0 > refreshed_java + 1 && recovered.1 == recovered.0 + 1);
    }

    // 4. 早先 Rust 按表名序列写入的刷新令牌主键越过了共用序列：启动检查报出并给出 setval，执行后照常签发
    if postgres {
        let ahead = next_value(db, SHARED_SEQUENCE).await + 10;
        let family = synthetic_token();
        insert_row(
            db,
            "INSERT INTO system_oauth2_refresh_token \
             (id, user_id, refresh_token, user_type, client_id, expires_time, create_time, update_time, tenant_id) \
             VALUES (?, ?, ?, 2, 'default', ?, ?, ?, ?)",
            vec![
                ahead.into(),
                user.into(),
                family.clone().into(),
                tomorrow().into(),
                yudao_framework::common::util::time::now().into(),
                yudao_framework::common::util::time::now().into(),
                tenant.into(),
            ],
        )
        .await;
        let error = yudao_server::check_schema(db)
            .await
            .expect_err("共用序列落后于刷新令牌主键时启动检查应失败")
            .to_string();
        assert!(
            error.contains(yudao_framework::db::AFTER_IMPORT_SCRIPT)
                && error.contains(&format!(
                    "system_oauth2_refresh_token.id 已用的编号 {ahead}"
                )),
            "{error}"
        );
        // 部署脚本：本用例此时没有其它写入方
        db.execute_unprepared(common::AFTER_IMPORT_SQL)
            .await
            .unwrap();
        yudao_server::check_schema(db)
            .await
            .expect("执行部署脚本后启动检查应通过");
        let after = login_ok(&app, tenant, "rusttokseq").await;
        assert_eq!(after.0, ahead + 1, "{after:?}");
        assert_eq!(
            refresh_id(db, &family).await,
            Some(ahead),
            "早先写入的行应保留"
        );
        let family_issued = (ahead, 0, family);
        let body = refresh(&app, tenant, &family_issued.2).await;
        assert_eq!(body["code"], 0, "早先写入的刷新令牌应能刷新: {body}");
    }

    fixture.cleanup(db).await;
}
