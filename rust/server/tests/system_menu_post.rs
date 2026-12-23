//! 菜单与岗位维护接口，对照 Java 9be291b8 的 `MenuController`/`MenuServiceImpl`、`PostController`/`PostServiceImpl`；
//! 另含部门、用户修改不带编号时的 `DeptServiceImpl`、`AdminUserServiceImpl` 行为。
//!
//! 菜单表不带租户（全局），测试菜单名以 `rust-it-mp` 开头，开始与结束时物理删除；岗位、角色菜单带租户，按两租户验证隔离。

mod common;

use axum::http::Method;
use common::{Fixture, TestApp, execute, query};
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};

const MISSING: i64 = 987_654_321_012;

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

    async fn get(&self, app: &TestApp, uri: &str) -> Json {
        app.get(uri, &self.headers()).await
    }

    async fn send(&self, app: &TestApp, method: Method, uri: &str, body: Json) -> Json {
        app.send(method, uri, &self.headers(), Some(&body)).await
    }

    async fn delete(&self, app: &TestApp, uri: &str) -> Json {
        app.send(Method::DELETE, uri, &self.headers(), None).await
    }
}

async fn login(app: &TestApp, tenant_id: i64, username: &str) -> Session {
    let tenant = tenant_id.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": username, "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    Session {
        tenant,
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    }
}

/// 租户内的用户，挂一个角色（`super_admin` 编码即超级管理员），角色按权限标识授权菜单。
async fn user_with_role(
    app: &TestApp,
    fixture: &Fixture,
    tenant: i64,
    username: &str,
    role_code: &str,
    permissions: &[&str],
) -> (Session, i64) {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, role_code, 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    for menu in menu_ids_by_permission(&app.db, permissions).await {
        fixture.role_menu(&app.db, tenant, role, menu).await;
    }
    (login(app, tenant, username).await, role)
}

async fn menu_ids_by_permission(db: &DatabaseConnection, permissions: &[&str]) -> Vec<i64> {
    if permissions.is_empty() {
        return Vec::new();
    }
    let placeholders = vec!["?"; permissions.len()].join(",");
    query(
        db,
        &format!("SELECT id FROM system_menu WHERE deleted = 0 AND permission IN ({placeholders})"),
        permissions.iter().map(|value| (*value).into()).collect(),
    )
    .await
    .iter()
    .map(|row| row.try_get::<i64>("", "id").unwrap())
    .collect()
}

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

fn as_id(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|value| value.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号：{value}"))
}

fn id_of(body: &Json) -> i64 {
    as_id(ok(body))
}

fn assert_error(body: &Json, code: i64, msg: &str) {
    assert_eq!(
        (&body["code"], &body["msg"]),
        (&json!(code), &json!(msg)),
        "{body}"
    );
}

/// 列表里按名称前缀筛出本测试的数据，保留接口返回的顺序。
fn ours<'a>(list: &'a Json, prefix: &str) -> Vec<&'a Json> {
    list.as_array()
        .unwrap()
        .iter()
        .filter(|item| {
            item["name"]
                .as_str()
                .is_some_and(|name| name.starts_with(prefix))
        })
        .collect()
}

fn ids(items: &[&Json]) -> Vec<i64> {
    items.iter().map(|item| as_id(&item["id"])).collect()
}

fn keys(item: &Json) -> Vec<&str> {
    let mut keys: Vec<&str> = item
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    keys.sort_unstable();
    keys
}

async fn count(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(db, sql, values).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

async fn cleanup_menus(db: &DatabaseConnection) {
    execute(
        db,
        "DELETE FROM system_menu WHERE name LIKE 'rust-it-mp%'",
        vec![],
    )
    .await;
    execute(
        db,
        "DELETE FROM system_tenant_package WHERE name LIKE 'rust-it-mp%'",
        vec![],
    )
    .await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn menu_maintenance_matches_java() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("menu-mt");
    fixture.cleanup(&app.db).await;
    cleanup_menus(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, _) =
        user_with_role(&app, &fixture, tenant, "rustmpadmin", "super_admin", &[]).await;
    let create = |body: Json| {
        let (app, admin) = (&app, &admin);
        async move {
            admin
                .send(app, Method::POST, "/admin-api/system/menu/create", body)
                .await
        }
    };
    let update = |body: Json| {
        let (app, admin) = (&app, &admin);
        async move {
            admin
                .send(app, Method::PUT, "/admin-api/system/menu/update", body)
                .await
        }
    };

    // 单字段校验（MenuSaveVO）
    let body = create(json!({"type": 1, "sort": 1, "parentId": 0, "status": 0})).await;
    assert_error(&body, 400, "请求参数不正确:菜单名称不能为空");
    let body = create(json!({"name": "rust-it-mp-x", "sort": 1, "parentId": 0, "status": 0})).await;
    assert_error(&body, 400, "请求参数不正确:菜单类型不能为空");

    // 目录 → 菜单 → 按钮；按钮的组件、组件名、图标、路由按 initMenuProperty 置空
    let dir = id_of(
        &create(json!({"name": "rust-it-mp-dir", "type": 1, "sort": 2, "parentId": 0, "path": "/rust-it-mp",
                       "icon": "ep:menu", "status": 0, "visible": true, "keepAlive": true, "alwaysShow": true}))
        .await,
    );
    let page = id_of(
        &create(json!({"name": "rust-it-mp-page", "type": 2, "sort": 5, "parentId": dir, "path": "page",
                       "icon": "ep:document", "component": "system/rust/index", "componentName": "RustItMpPage",
                       "status": 0, "visible": false, "keepAlive": false, "alwaysShow": false}))
        .await,
    );
    let button = id_of(
        &create(json!({"name": "rust-it-mp-button", "permission": "rust:it-mp:query", "type": 3, "sort": 1,
                       "parentId": page, "path": "x", "icon": "y", "component": "z", "componentName": "RustItMpButton",
                       "status": 0}))
        .await,
    );
    let got = admin
        .get(&app, &format!("/admin-api/system/menu/get?id={button}"))
        .await;
    let got = ok(&got);
    assert_eq!(
        keys(got),
        [
            "alwaysShow",
            "component",
            "componentName",
            "createTime",
            "icon",
            "id",
            "keepAlive",
            "name",
            "parentId",
            "path",
            "permission",
            "sort",
            "status",
            "type",
            "visible"
        ]
    );
    assert_eq!(
        (
            &got["path"],
            &got["icon"],
            &got["component"],
            &got["componentName"],
            &got["permission"],
            &got["type"],
            as_id(&got["parentId"])
        ),
        (
            &json!(""),
            &json!(""),
            &json!(""),
            &json!(""),
            &json!("rust:it-mp:query"),
            &json!(3),
            page
        )
    );
    assert!(got["createTime"].is_i64(), "{got}");

    // 父菜单与名称、组件名校验
    let body = create(
        json!({"name": "rust-it-mp-page", "type": 2, "sort": 1, "parentId": dir, "status": 0}),
    )
    .await;
    assert_error(&body, 1_002_001_000, "已经存在该名字的菜单");
    let sibling = id_of(
        &create(
            json!({"name": "rust-it-mp-page", "type": 2, "sort": 3, "parentId": 0, "status": 0}),
        )
        .await,
    );
    let body = create(
        json!({"name": "rust-it-mp-x", "type": 2, "sort": 1, "parentId": MISSING, "status": 0}),
    )
    .await;
    assert_error(&body, 1_002_001_001, "父菜单不存在");
    let body = create(
        json!({"name": "rust-it-mp-x", "type": 3, "sort": 1, "parentId": button, "status": 0}),
    )
    .await;
    assert_error(&body, 1_002_001_005, "父菜单的类型必须是目录或者菜单");
    let body = create(
        json!({"name": "rust-it-mp-x", "type": 2, "sort": 1, "parentId": 0, "status": 0,
                             "componentName": "RustItMpPage"}),
    )
    .await;
    assert_error(&body, 1_002_001_006, "已经存在该组件名的菜单");

    // 修改：不存在、父菜单是自己；未传的字段不更新（updateById 跳过 null）
    let body = update(json!({"id": MISSING, "name": "rust-it-mp-x", "type": 2, "sort": 1, "parentId": 0, "status": 0})).await;
    assert_error(&body, 1_002_001_003, "菜单不存在");
    let body = update(json!({"id": page, "name": "rust-it-mp-page", "type": 2, "sort": 5, "parentId": page, "status": 0})).await;
    assert_error(&body, 1_002_001_002, "不能设置自己为父菜单");
    let body = update(json!({"id": page, "name": "rust-it-mp-page", "type": 2, "sort": 1, "parentId": dir, "status": 0,
                             "componentName": "RustItMpPage"}))
        .await;
    assert_eq!(ok(&body), &json!(true));
    let body = update(json!({"id": page, "name": "rust-it-mp-page2", "type": 2, "sort": 5, "parentId": dir, "status": 0})).await;
    assert_eq!(ok(&body), &json!(true));
    let got = admin
        .get(&app, &format!("/admin-api/system/menu/get?id={page}"))
        .await;
    let got = ok(&got);
    assert_eq!(
        (
            &got["name"],
            &got["sort"],
            &got["icon"],
            &got["componentName"],
            &got["visible"]
        ),
        (
            &json!("rust-it-mp-page2"),
            &json!(5),
            &json!("ep:document"),
            &json!("RustItMpPage"),
            &json!(false)
        )
    );

    // 停用的菜单与其子按钮
    let off = id_of(
        &create(
            json!({"name": "rust-it-mp-off", "type": 2, "sort": 4, "parentId": dir, "status": 1}),
        )
        .await,
    );
    let off_button = id_of(
        &create(json!({"name": "rust-it-mp-offbtn", "permission": "rust:it-mp:off", "type": 3, "sort": 6,
                       "parentId": off, "status": 0}))
        .await,
    );

    // 列表：名称模糊、状态精确，按 sort 升序；精简列表只含开启且祖先都开启的
    let list = admin
        .get(&app, "/admin-api/system/menu/list?name=rust-it-mp")
        .await;
    assert_eq!(
        ids(&ours(ok(&list), "rust-it-mp")),
        [button, dir, sibling, off, page, off_button]
    );
    let list = admin
        .get(&app, "/admin-api/system/menu/list?name=rust-it-mp&status=1")
        .await;
    assert_eq!(ids(&ours(ok(&list), "rust-it-mp")), [off]);
    // 名称过滤的负样本：整个返回列表只有名称含「rust-it-mp-p」的两条，其余测试菜单与种子菜单都不在
    let list = admin
        .get(&app, "/admin-api/system/menu/list?name=rust-it-mp-p")
        .await;
    let all: Vec<&Json> = ok(&list).as_array().unwrap().iter().collect();
    assert_eq!(ids(&all), [sibling, page]);
    for uri in [
        "/admin-api/system/menu/simple-list",
        "/admin-api/system/menu/list-all-simple",
    ] {
        let list = admin.get(&app, uri).await;
        let items = ours(ok(&list), "rust-it-mp");
        assert_eq!(ids(&items), [button, dir, sibling, page], "{uri}");
        assert_eq!(keys(items[0]), ["id", "name", "parentId", "type"], "{uri}");
    }

    // 非系统租户的普通角色：列表按租户套餐过滤（系统租户、超级管理员不过滤）
    let package = common::execute(
        &app.db,
        "INSERT INTO system_tenant_package (name, status, remark, menu_ids) VALUES ('rust-it-mp-pkg', 0, '', ?)",
        vec![format!("[{dir},{page},{off}]").into()],
    )
    .await
    .last_insert_id();
    let tenant_p = common::execute(
        &app.db,
        "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) \
         VALUES (?, 'rust-it', 0, '', ?, ?, 100)",
        vec![
            format!("{}-p", fixture.tag).into(),
            i64::try_from(package).unwrap().into(),
            chrono::NaiveDate::from_ymd_opt(2099, 1, 1)
                .unwrap()
                .and_hms_opt(0, 0, 0)
                .unwrap()
                .into(),
        ],
    )
    .await
    .last_insert_id();
    let tenant_p = i64::try_from(tenant_p).unwrap();
    let (viewer, viewer_role) = user_with_role(
        &app,
        &fixture,
        tenant_p,
        "rustmpviewer",
        "rust_mp_viewer",
        &["system:menu:query"],
    )
    .await;
    let list = viewer
        .get(&app, "/admin-api/system/menu/list?name=rust-it-mp")
        .await;
    assert_eq!(ids(&ours(ok(&list), "rust-it-mp")), [dir, off, page]);
    let list = viewer.get(&app, "/admin-api/system/menu/simple-list").await;
    assert_eq!(ids(&ours(ok(&list), "rust-it-mp")), [dir, page]);
    // 没有菜单权限：403
    let body = viewer
        .send(
            &app,
            Method::POST,
            "/admin-api/system/menu/create",
            json!({"name": "rust-it-mp-x", "type": 1, "sort": 1, "parentId": 0, "status": 0}),
        )
        .await;
    assert_error(&body, 403, "没有该操作权限");

    // 删除：先查子菜单、再查存在；只删当前租户的角色菜单（RoleMenuDO 是租户表）
    let body = admin
        .delete(&app, &format!("/admin-api/system/menu/delete?id={dir}"))
        .await;
    assert_error(&body, 1_002_001_004, "存在子菜单，无法删除");
    let body = admin
        .delete(&app, &format!("/admin-api/system/menu/delete?id={MISSING}"))
        .await;
    assert_error(&body, 1_002_001_003, "菜单不存在");
    let own_role = fixture.role(&app.db, tenant, "rust_mp_owner", 0).await;
    fixture.role_menu(&app.db, tenant, own_role, button).await;
    fixture
        .role_menu(&app.db, tenant_p, viewer_role, button)
        .await;
    let body = admin
        .delete(&app, &format!("/admin-api/system/menu/delete?id={button}"))
        .await;
    assert_eq!(ok(&body), &json!(true));
    let got = admin
        .get(&app, &format!("/admin-api/system/menu/get?id={button}"))
        .await;
    assert!(ok(&got).is_null(), "{got}");
    let role_menus = |menu: i64, tenant_id: i64| {
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_role_menu WHERE menu_id = ? AND tenant_id = ? AND deleted = 0",
            vec![menu.into(), tenant_id.into()],
        )
    };
    assert_eq!(
        (
            role_menus(button, tenant).await,
            role_menus(button, tenant_p).await
        ),
        (0, 1)
    );

    // 批量删除：逐个查子菜单（同批的子菜单尚未删除），失败整体不删；不校验存在。两个目标菜单在两个租户
    // 都授给了角色：成功删除后只清掉当前租户的授权（Java 逐个 processMenuDeleted）
    for menu in [off, off_button] {
        fixture.role_menu(&app.db, tenant, own_role, menu).await;
        fixture
            .role_menu(&app.db, tenant_p, viewer_role, menu)
            .await;
    }
    let body = admin
        .delete(
            &app,
            &format!("/admin-api/system/menu/delete-list?ids={off_button},{off}"),
        )
        .await;
    assert_error(&body, 1_002_001_004, "存在子菜单，无法删除");
    let alive = || {
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_menu WHERE name LIKE 'rust-it-mp-off%' AND deleted = 0",
            vec![],
        )
    };
    assert_eq!(alive().await, 2);
    for menu in [off, off_button] {
        assert_eq!(
            (
                role_menus(menu, tenant).await,
                role_menus(menu, tenant_p).await
            ),
            (1, 1),
            "失败时授权不动"
        );
    }
    let body = admin
        .delete(
            &app,
            &format!("/admin-api/system/menu/delete-list?ids={off_button},{MISSING}"),
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    let body = admin
        .delete(
            &app,
            &format!("/admin-api/system/menu/delete-list?ids={off}"),
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    assert_eq!(alive().await, 0);
    for menu in [off, off_button] {
        assert_eq!(
            (
                role_menus(menu, tenant).await,
                role_menus(menu, tenant_p).await
            ),
            (0, 1),
            "只清当前租户的授权"
        );
    }

    cleanup_menus(&app.db).await;
    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn post_maintenance_matches_java() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("post-mt");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let (admin, _) =
        user_with_role(&app, &fixture, tenant_a, "rustpmadmin", "super_admin", &[]).await;
    let (other, _) =
        user_with_role(&app, &fixture, tenant_b, "rustpmother", "super_admin", &[]).await;
    let send = |session: &'static str, method: Method, uri: &'static str, body: Json| {
        let (app, session) = (&app, if session == "a" { &admin } else { &other });
        async move { session.send(app, method, uri, body).await }
    };
    let create = |session: &'static str, body: Json| {
        send(session, Method::POST, "/admin-api/system/post/create", body)
    };
    let update = |session: &'static str, body: Json| {
        send(session, Method::PUT, "/admin-api/system/post/update", body)
    };

    // 单字段校验（PostSaveReqVO）
    let body = create("a", json!({"code": "rust_it_pm", "sort": 1, "status": 0})).await;
    assert_error(&body, 400, "请求参数不正确:岗位名称不能为空");
    let body = create("a", json!({"name": "rust-it-pm", "sort": 1, "status": 0})).await;
    assert_error(&body, 400, "请求参数不正确:岗位编码不能为空");
    let body = create(
        "a",
        json!({"name": "rust-it-pm", "code": "rust_it_pm", "status": 0}),
    )
    .await;
    assert_error(&body, 400, "请求参数不正确:显示顺序不能为空");
    let body = create(
        "a",
        json!({"name": "rust-it-pm", "code": "rust_it_pm", "sort": 1, "status": 5}),
    )
    .await;
    assert_error(&body, 400, "请求参数不正确:必须在指定范围 [0, 1]");

    let p1 = id_of(&create("a", json!({"name": "rust-it-pm-a", "code": "rust_it_pm_a", "sort": 2, "status": 0, "remark": "备注A"})).await);
    let p2 = id_of(
        &create(
            "a",
            json!({"name": "rust-it-pm-b", "code": "rust_it_pm_b", "sort": 1, "status": 1}),
        )
        .await,
    );
    let p3 = id_of(
        &create(
            "a",
            json!({"name": "rust-it-pm-c", "code": "rust_it_pm_c", "sort": 0, "status": 0}),
        )
        .await,
    );
    let body = create(
        "a",
        json!({"name": "rust-it-pm-a", "code": "rust_it_pm_x", "sort": 1, "status": 0}),
    )
    .await;
    assert_error(&body, 1_002_005_002, "已经存在该名字的岗位");
    let body = create(
        "a",
        json!({"name": "rust-it-pm-x", "code": "rust_it_pm_a", "sort": 1, "status": 0}),
    )
    .await;
    assert_error(&body, 1_002_005_003, "已经存在该标识的岗位");

    // 修改：不存在报错；不带编号时 Java 只查重、updateById 不命中，照常成功
    let body = update(
        "a",
        json!({"id": MISSING, "name": "rust-it-pm-x", "code": "rust_it_pm_x", "sort": 1}),
    )
    .await;
    assert_error(&body, 1_002_005_000, "当前岗位不存在");
    let body = update(
        "a",
        json!({"name": "rust-it-pm-a", "code": "rust_it_pm_x", "sort": 1}),
    )
    .await;
    assert_error(&body, 1_002_005_002, "已经存在该名字的岗位");
    let body = update(
        "a",
        json!({"name": "rust-it-pm-y", "code": "rust_it_pm_b", "sort": 1}),
    )
    .await;
    assert_error(&body, 1_002_005_003, "已经存在该标识的岗位");
    let body = update(
        "a",
        json!({"name": "rust-it-pm-x", "code": "rust_it_pm_x", "sort": 9}),
    )
    .await;
    assert_eq!(ok(&body), &json!(true));
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) FROM system_post WHERE code = 'rust_it_pm_x'",
            vec![]
        )
        .await,
        0
    );
    // 未传的字段不更新
    let body = update(
        "a",
        json!({"id": p1, "name": "rust-it-pm-a2", "code": "rust_it_pm_a", "sort": 3}),
    )
    .await;
    assert_eq!(ok(&body), &json!(true));
    let got = admin
        .get(&app, &format!("/admin-api/system/post/get?id={p1}"))
        .await;
    let got = ok(&got);
    assert_eq!(
        keys(got),
        [
            "code",
            "createTime",
            "id",
            "name",
            "remark",
            "sort",
            "status"
        ]
    );
    assert_eq!(
        (
            &got["name"],
            &got["code"],
            &got["sort"],
            &got["status"],
            &got["remark"]
        ),
        (
            &json!("rust-it-pm-a2"),
            &json!("rust_it_pm_a"),
            &json!(3),
            &json!(0),
            &json!("备注A")
        )
    );
    assert!(got["createTime"].is_i64(), "{got}");

    // 分页：编码、名称模糊，状态精确，编号倒序
    let page = |session: &'static str, filter: &'static str| {
        let (app, session) = (&app, if session == "a" { &admin } else { &other });
        async move {
            let body = session
                .get(
                    app,
                    &format!("/admin-api/system/post/page?pageNo=1&pageSize=100&{filter}"),
                )
                .await;
            let data = ok(&body).clone();
            (
                ids(&ours(&data["list"], "rust-it-pm")),
                data["total"].clone(),
            )
        }
    };
    assert_eq!(
        page("a", "name=rust-it-pm").await,
        (vec![p3, p2, p1], json!(3))
    );
    assert_eq!(page("a", "code=it_pm_b").await, (vec![p2], json!(1)));
    // 名称过滤的负样本：本租户另两条岗位名称不含过滤值，服务端总数只计命中的一条
    assert_eq!(page("a", "name=pm-a").await, (vec![p1], json!(1)));
    assert_eq!(page("a", "name=pm-c").await, (vec![p3], json!(1)));
    assert_eq!(
        page("a", "name=rust-it-pm&status=1").await,
        (vec![p2], json!(1))
    );
    // 精简列表：只含开启的，按 sort 升序，字段只有编号与名称
    for uri in [
        "/admin-api/system/post/simple-list",
        "/admin-api/system/post/list-all-simple",
    ] {
        let list = admin.get(&app, uri).await;
        let items = ours(ok(&list), "rust-it-pm");
        assert_eq!(ids(&items), [p3, p1], "{uri}");
        assert_eq!(keys(items[0]), ["id", "name"], "{uri}");
    }

    // 另一租户：看不到、改不了、删不了；同名同编码可以新建
    assert_eq!(page("b", "name=rust-it-pm").await, (vec![], json!(0)));
    let got = other
        .get(&app, &format!("/admin-api/system/post/get?id={p1}"))
        .await;
    assert!(ok(&got).is_null(), "{got}");
    let body = update(
        "b",
        json!({"id": p1, "name": "rust-it-pm-b2", "code": "rust_it_pm_b2", "sort": 1}),
    )
    .await;
    assert_error(&body, 1_002_005_000, "当前岗位不存在");
    let body = other
        .delete(&app, &format!("/admin-api/system/post/delete?id={p1}"))
        .await;
    assert_error(&body, 1_002_005_000, "当前岗位不存在");
    let body = other
        .delete(
            &app,
            &format!("/admin-api/system/post/delete-list?ids={p1},{p2}"),
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    let b1 = id_of(
        &create(
            "b",
            json!({"name": "rust-it-pm-a2", "code": "rust_it_pm_a", "sort": 1, "status": 0}),
        )
        .await,
    );
    assert_eq!(
        page("a", "name=rust-it-pm").await,
        (vec![p3, p2, p1], json!(3))
    );

    // 没有岗位权限：403
    let (plain, _) = user_with_role(
        &app,
        &fixture,
        tenant_a,
        "rustpmplain",
        "rust_pm_plain",
        &[],
    )
    .await;
    let body = plain
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/post/update",
            json!({"id": p1, "name": "rust-it-pm-a3", "code": "rust_it_pm_a", "sort": 1}),
        )
        .await;
    assert_error(&body, 403, "没有该操作权限");

    // 删除：不存在报错；批量删除不校验存在
    let body = admin
        .delete(&app, &format!("/admin-api/system/post/delete?id={MISSING}"))
        .await;
    assert_error(&body, 1_002_005_000, "当前岗位不存在");
    let body = admin
        .delete(&app, &format!("/admin-api/system/post/delete?id={p3}"))
        .await;
    assert_eq!(ok(&body), &json!(true));
    let got = admin
        .get(&app, &format!("/admin-api/system/post/get?id={p3}"))
        .await;
    assert!(ok(&got).is_null(), "{got}");
    let body = admin
        .delete(
            &app,
            &format!("/admin-api/system/post/delete-list?ids={p1},{p2},{MISSING}"),
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    assert_eq!(page("a", "name=rust-it-pm").await, (vec![], json!(0)));
    assert_eq!(page("b", "name=rust-it-pm").await, (vec![b1], json!(1)));

    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn dept_update_without_id_matches_java() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("dept-noid");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, _) =
        user_with_role(&app, &fixture, tenant, "rustdnadmin", "super_admin", &[]).await;
    let dept = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/system/dept/create",
                json!({"name": "rust-it-dn-a", "parentId": 0, "sort": 1, "status": 0}),
            )
            .await,
    );
    let update = |body: Json| {
        let (app, admin) = (&app, &admin);
        async move {
            admin
                .send(app, Method::PUT, "/admin-api/system/dept/update", body)
                .await
        }
    };

    // Java validateDeptExists(null) 直接返回：父部门、名称按新增校验，updateById 不命中任何行
    let body = update(json!({"name": "rust-it-dn-a", "parentId": 0, "sort": 1, "status": 0})).await;
    assert_error(&body, 1_002_004_000, "已经存在该名字的部门");
    let body =
        update(json!({"name": "rust-it-dn-x", "parentId": MISSING, "sort": 1, "status": 0})).await;
    assert_error(&body, 1_002_004_001, "父级部门不存在");
    let body =
        update(json!({"name": "rust-it-dn-b", "parentId": dept, "sort": 9, "status": 1})).await;
    assert_eq!(ok(&body), &json!(true));
    let body = update(
        json!({"id": MISSING, "name": "rust-it-dn-b", "parentId": 0, "sort": 1, "status": 0}),
    )
    .await;
    assert_error(&body, 1_002_004_002, "当前部门不存在");
    let names: Vec<String> = query(
        &app.db,
        "SELECT name FROM system_dept WHERE tenant_id = ? ORDER BY id",
        vec![tenant.into()],
    )
    .await
    .iter()
    .map(|row| row.try_get::<String>("", "name").unwrap())
    .collect();
    assert_eq!(names, ["rust-it-dn-a"]);

    fixture.cleanup(&app.db).await;
}

/// 租户内 `user_id` 为 0 的岗位关联、用户数、「更新用户」操作日志数。
async fn user_update_effects(db: &DatabaseConnection, tenant: i64) -> (Vec<i64>, i64, i64) {
    let posts = query(
        db,
        "SELECT post_id FROM system_user_post WHERE tenant_id = ? AND user_id = 0 AND deleted = 0 ORDER BY post_id",
        vec![tenant.into()],
    )
    .await
    .iter()
    .map(|row| row.try_get::<i64>("", "post_id").unwrap())
    .collect();
    let users = count(
        db,
        "SELECT COUNT(*) FROM system_users WHERE tenant_id = ?",
        vec![tenant.into()],
    )
    .await;
    let logs = count(
        db,
        "SELECT COUNT(*) FROM system_operate_log WHERE tenant_id = ? AND sub_type = '更新用户'",
        vec![tenant.into()],
    )
    .await;
    (posts, users, logs)
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn user_update_without_id_matches_java() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("user-noid");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, _) =
        user_with_role(&app, &fixture, tenant, "rustunadmin", "super_admin", &[]).await;
    let mut posts = Vec::new();
    for (name, code) in [
        ("rust-it-un-a", "rust_it_un_a"),
        ("rust-it-un-b", "rust_it_un_b"),
    ] {
        let body = json!({"name": name, "code": code, "sort": 1, "status": 0});
        let uri = "/admin-api/system/post/create";
        posts.push(id_of(&admin.send(&app, Method::POST, uri, body).await));
    }
    posts.sort_unstable();
    let (first, second) = (posts[0], posts[1]);
    // 不带编号时 `UserSaveReqVO` 要求有密码
    let update = |username: &'static str, extra: Json| {
        let (app, admin) = (&app, &admin);
        async move {
            let mut body = json!({"username": username, "password": "pass1234"});
            body.as_object_mut()
                .unwrap()
                .extend(extra.as_object().unwrap().clone());
            admin
                .send(app, Method::PUT, "/admin-api/system/user/update", body)
                .await
        }
    };

    // 账号已占用：先于其它分支报错
    let body = update(
        "rustunadmin",
        json!({"nickname": "昵称", "postIds": [first]}),
    )
    .await;
    assert_error(&body, 1_002_003_000, "用户账号已经存在");
    // 昵称（含空串）或头像不为 null：系统异常
    for extra in [
        json!({"nickname": "昵称"}),
        json!({"nickname": ""}),
        json!({"avatar": "https://example.com/a.png"}),
    ] {
        let body = update("rustunnew", extra).await;
        assert_error(&body, 500, "系统异常");
    }
    // 昵称、头像、岗位都没有：成功，不写入
    for extra in [json!({}), json!({"postIds": []}), json!({"remark": "备注"})] {
        let body = update("rustunnew", extra).await;
        assert_eq!(ok(&body), &json!(true));
    }
    assert_eq!(
        user_update_effects(&app.db, tenant).await,
        (vec![], 1, 0),
        "以上请求都不写库"
    );

    // 只带岗位：成功，写入 user_id 为 0 的关联；同样的请求再来一次，又插入一遍
    for expected in [vec![first, second], vec![first, first, second, second]] {
        let body = update("rustunnew", json!({"postIds": [second, first]})).await;
        assert_eq!(ok(&body), &json!(true));
        assert_eq!(user_update_effects(&app.db, tenant).await, (expected, 1, 0));
    }

    // 岗位加昵称或头像：系统异常，岗位关联一起回滚
    for extra in [
        json!({"postIds": [first, second], "nickname": "昵称"}),
        json!({"postIds": [first, second], "avatar": "https://example.com/a.png"}),
    ] {
        let body = update("rustunnew", extra).await;
        assert_error(&body, 500, "系统异常");
        assert_eq!(
            user_update_effects(&app.db, tenant).await,
            (vec![first, first, second, second], 1, 0)
        );
    }

    // 岗位不存在：校验先报错，不写入
    let body = update("rustunnew", json!({"postIds": [first, MISSING]})).await;
    assert_error(&body, 1_002_005_000, "当前岗位不存在");
    assert_eq!(
        user_update_effects(&app.db, tenant).await,
        (vec![first, first, second, second], 1, 0)
    );

    // 按租户清理，包括 user_id 为 0 的关联
    fixture.cleanup(&app.db).await;
    assert_eq!(user_update_effects(&app.db, tenant).await, (vec![], 0, 0));
}
