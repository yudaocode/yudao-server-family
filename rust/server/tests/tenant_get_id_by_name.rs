//! `GET /admin-api/system/tenant/get-id-by-name`，连接真实 MySQL。
//!
//! 断言来源（Java 基线 `9be291b8`）：
//! - `TenantController#getTenantIdByName`：`@RequestParam("name")`、`@PermitAll`、`@TenantIgnore`，
//!   返回 `success(tenant != null ? tenant.getId() : null)`；
//! - `TenantMapper#selectByName` → `BaseMapperX#selectOne`：MyBatis-Plus 逻辑删除 `deleted = 0`，多于一条抛
//!   `TooManyResultsException`；
//! - `GlobalExceptionHandler`：缺参 `请求参数缺失:name`、兜底 `500 系统异常`，均为 HTTP 200；
//! - `CommonResult#success`：`msg` 为空字符串；`NumberSerializer`：安全整数边界外输出字符串。

mod common;

use sea_orm::{DatabaseConnection, Value};

use common::TestApp;
use serde_json::json;

use common::{encode, execute, get_json};

/// 插入测试租户，返回编号；`id` 为 `Some` 时显式指定编号，否则取自增值。
async fn insert_tenant(db: &DatabaseConnection, id: Option<i64>, name: &str, deleted: bool) -> i64 {
    // 不指定编号时省略 `id` 列（MySQL 自增；PostgreSQL 由测试公共层取序列）
    let (columns, values, mut params) = match id {
        Some(id) => ("id, ", "?, ", vec![Value::from(id)]),
        None => ("", "", Vec::new()),
    };
    params.extend([name.into(), Value::from(i32::from(deleted))]);
    let result = execute(
        db,
        &format!(
            "INSERT INTO system_tenant \
             ({columns}name, contact_name, status, package_id, expire_time, account_count, deleted) \
             VALUES ({values}?, 'rust-it', 0, 0, '2099-01-01 00:00:00', 1, ?)"
        ),
        params,
    )
    .await;
    id.unwrap_or_else(|| i64::try_from(result.last_insert_id()).unwrap())
}

async fn delete_tenants(db: &DatabaseConnection, name: &str) {
    execute(
        db,
        "DELETE FROM system_tenant WHERE name = ?",
        vec![name.into()],
    )
    .await;
}

async fn get_id_by_name(app: &TestApp, name: &str) -> serde_json::Value {
    let uri = format!(
        "/admin-api/system/tenant/get-id-by-name?name={}",
        encode(name)
    );
    get_json(app, &uri, &[]).await
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn found_returns_tenant_id() {
    let app = TestApp::new().await;
    let db = app.db.clone();
    let name = "rust-it 租户 found";
    delete_tenants(&db, name).await;
    let id = insert_tenant(&db, None, name, false).await;

    assert_eq!(
        get_id_by_name(&app, name).await,
        json!({"code": 0, "msg": "", "data": id})
    );

    delete_tenants(&db, name).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn not_found_returns_null() {
    let app = TestApp::new().await;
    let db = app.db.clone();
    let name = "rust-it not exists";
    delete_tenants(&db, name).await;

    assert_eq!(
        get_id_by_name(&app, name).await,
        json!({"code": 0, "msg": "", "data": null})
    );
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn soft_deleted_is_invisible() {
    let app = TestApp::new().await;
    let db = app.db.clone();
    let name = "rust-it soft deleted";
    delete_tenants(&db, name).await;
    insert_tenant(&db, None, name, true).await;

    assert_eq!(
        get_id_by_name(&app, name).await,
        json!({"code": 0, "msg": "", "data": null})
    );

    // 同名的已删除记录不参与 selectOne 的多条判断
    let id = insert_tenant(&db, None, name, false).await;
    assert_eq!(
        get_id_by_name(&app, name).await,
        json!({"code": 0, "msg": "", "data": id})
    );

    delete_tenants(&db, name).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn duplicate_active_names_is_system_error() {
    let app = TestApp::new().await;
    let db = app.db.clone();
    let name = "rust-it duplicate";
    delete_tenants(&db, name).await;
    insert_tenant(&db, None, name, false).await;
    insert_tenant(&db, None, name, false).await;

    assert_eq!(
        get_id_by_name(&app, name).await,
        json!({"code": 500, "msg": "系统异常", "data": null})
    );

    delete_tenants(&db, name).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn missing_name_is_bad_request() {
    let app = TestApp::new().await;
    for uri in [
        "/admin-api/system/tenant/get-id-by-name",
        "/admin-api/system/tenant/get-id-by-name?Name=x",
    ] {
        assert_eq!(
            get_json(&app, uri, &[]).await,
            json!({"code": 400, "msg": "请求参数缺失:name", "data": null}),
            "{uri}"
        );
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn empty_name_is_present_and_not_found() {
    let app = TestApp::new().await;
    for uri in [
        "/admin-api/system/tenant/get-id-by-name?name=",
        "/admin-api/system/tenant/get-id-by-name?name",
    ] {
        assert_eq!(
            get_json(&app, uri, &[]).await,
            json!({"code": 0, "msg": "", "data": null}),
            "{uri}"
        );
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn tenant_header_is_not_required() {
    let app = TestApp::new().await;
    let db = app.db.clone();
    let name = "rust-it ignore headers";
    delete_tenants(&db, name).await;
    let id = insert_tenant(&db, None, name, false).await;
    let uri = format!(
        "/admin-api/system/tenant/get-id-by-name?name={}",
        encode(name)
    );

    // @TenantIgnore + 忽略租户的 URL：不要求、也不校验 tenant-id；@PermitAll：匿名可访问
    for headers in [
        &[][..],
        &[("tenant-id", "999999")][..],
        &[("tenant-id", "not-a-number")][..],
    ] {
        assert_eq!(
            get_json(&app, &uri, headers).await,
            json!({"code": 0, "msg": "", "data": id}),
            "{headers:?}"
        );
    }

    delete_tenants(&db, name).await;
}

/// 长整型契约：严格落在安全整数范围内输出数字，边界值输出字符串。
/// 用负编号覆盖，避免抬高表的 AUTO_INCREMENT；正向边界见 `yudao_framework::common::util::json` 的单元测试。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn long_id_boundary() {
    let app = TestApp::new().await;
    let db = app.db.clone();
    let inside = "rust-it long inside";
    let boundary = "rust-it long boundary";
    delete_tenants(&db, inside).await;
    delete_tenants(&db, boundary).await;
    insert_tenant(&db, Some(-9_007_199_254_740_990), inside, false).await;
    insert_tenant(&db, Some(-9_007_199_254_740_991), boundary, false).await;

    assert_eq!(
        get_id_by_name(&app, inside).await,
        json!({"code": 0, "msg": "", "data": -9_007_199_254_740_990_i64})
    );
    assert_eq!(
        get_id_by_name(&app, boundary).await,
        json!({"code": 0, "msg": "", "data": "-9007199254740991"})
    );

    delete_tenants(&db, inside).await;
    delete_tenants(&db, boundary).await;
}

/// 名称比较按 `system_tenant.name` 的排序规则 `utf8mb4_unicode_ci`（MySQL 专属，与同库的 Java 一致）。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL（sql/mysql/ruoyi-vue-pro.sql 初始化）与 Redis"]
async fn name_case_follows_database_collation() {
    let app = TestApp::new().await;
    let db = app.db.clone();
    let name = "rust-it collation";
    delete_tenants(&db, name).await;
    let id = insert_tenant(&db, None, name, false).await;

    // MySQL 的 `utf8mb4_unicode_ci` 不区分大小写；PostgreSQL 的 `=` 区分（与 Java 在同一种库上一致）
    let expected = if common::is_postgres(&db) {
        json!({"code": 0, "msg": "", "data": null})
    } else {
        json!({"code": 0, "msg": "", "data": id})
    };
    assert_eq!(get_id_by_name(&app, "RUST-IT COLLATION").await, expected);

    delete_tenants(&db, name).await;
}
