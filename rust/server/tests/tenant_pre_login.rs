//! 登录前的租户接口 `simple-list`、`get-by-website`，连接真实 MySQL。
//!
//! 断言来源（Java 基线 `9be291b8`）：`TenantController#getTenantSimpleList`、`#getTenantByWebsite`
//! （`@PermitAll @TenantIgnore`，类上 `@Validated`）；`TenantMapper#selectListByWebsite` 用 `FIND_IN_SET`。

mod common;

use serde_json::json;

use common::{Fixture, TestApp, encode, execute};

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn simple_list_only_enabled_with_null_fields() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("pre-list");
    fixture.cleanup(&app.db).await;
    let enabled = fixture
        .tenant(&app.db, "on", 0, "2020-01-01 00:00:00")
        .await;
    let disabled = fixture
        .tenant(&app.db, "off", 1, "2099-01-01 00:00:00")
        .await;

    let body = app.get("/admin-api/system/tenant/simple-list", &[]).await;
    assert_eq!(body["code"], 0);
    let list = body["data"].as_array().unwrap();
    let mine = list
        .iter()
        .find(|item| item["id"] == enabled)
        .expect("过期但开启的租户也在列表中");
    assert_eq!(
        mine,
        &json!({
            "id": enabled, "name": format!("{}-on", fixture.tag), "contactName": null, "contactMobile": null,
            "status": null, "websites": null, "packageId": null, "expireTime": null, "accountCount": null,
            "createTime": null
        })
    );
    assert!(list.iter().all(|item| item["id"] != disabled));
    assert!(list.iter().any(|item| item["id"] == 1));

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn get_by_website() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("pre-site");
    fixture.cleanup(&app.db).await;
    let on = fixture
        .tenant(&app.db, "on", 0, "2099-01-01 00:00:00")
        .await;
    let off = fixture
        .tenant(&app.db, "off", 1, "2099-01-01 00:00:00")
        .await;
    execute(
        &app.db,
        "UPDATE system_tenant SET websites = ? WHERE id = ?",
        vec![
            "rust-it-a.example.com,rust-it.example.com:3000".into(),
            on.into(),
        ],
    )
    .await;
    execute(
        &app.db,
        "UPDATE system_tenant SET websites = ? WHERE id = ?",
        vec!["rust-it-off.example.com".into(), off.into()],
    )
    .await;
    let get = |website: &str| {
        let uri = format!(
            "/admin-api/system/tenant/get-by-website?website={}",
            encode(website)
        );
        let app = app.clone();
        async move { app.get(&uri, &[("tenant-id", "not-checked")]).await }
    };

    let body = get("rust-it.example.com:3000").await;
    assert_eq!(body["data"]["id"], on);
    assert_eq!(body["data"]["name"], format!("{}-on", fixture.tag));
    assert!(body["data"]["websites"].is_null());
    // MySQL 的 `FIND_IN_SET` 按列排序规则不区分大小写；PostgreSQL 的 `POSITION` 区分（Java 同）
    let expected = if common::is_postgres(&app.db) {
        json!(null)
    } else {
        json!(on)
    };
    assert_eq!(
        get("RUST-IT-A.example.com").await["data"]["id"],
        expected,
        "大小写按数据库的比较规则"
    );
    assert_eq!(
        get("example.com").await,
        json!({"code": 0, "msg": "", "data": null}),
        "按逗号整项匹配"
    );
    assert_eq!(
        get("rust-it-off.example.com").await["data"],
        json!(null),
        "禁用租户返回 null"
    );

    for bad in ["http://a.cn", "a.cn/x", "", "a.cn:123456"] {
        assert_eq!(
            get(bad).await,
            json!({"code": 400, "msg": "请求参数不正确:网站域名格式不正确", "data": null}),
            "{bad}"
        );
    }
    let body = app
        .get("/admin-api/system/tenant/get-by-website", &[])
        .await;
    assert_eq!(
        body,
        json!({"code": 400, "msg": "请求参数缺失:website", "data": null})
    );
    // Spring 6.2：`website` 缺失时回退读取 `website[]`
    let body = app
        .get(
            "/admin-api/system/tenant/get-by-website?website%5B%5D=rust-it.example.com:3000",
            &[],
        )
        .await;
    assert_eq!(body["data"]["id"], on);

    fixture.cleanup(&app.db).await;
}
