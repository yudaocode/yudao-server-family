//! 创建请求带 `id` 的部门、岗位、字典类型、字典数据，对照 Java 9be291b8 的 `DeptServiceImpl#createDept`、
//! `PostServiceImpl#createPost`、`DictTypeServiceImpl#createDictType`、`DictDataServiceImpl#createDictData`：
//! `BeanUtils.toBean` 把请求的 `id` 复制进实体后单条 `insert`。
//!
//! - MySQL（`IdType.AUTO`）：非空的 `id` 照写，主键冲突为系统异常（500）；省略或 0 由自增列生成。
//! - PostgreSQL（`IdType.INPUT` 加 `@KeySequence`）：`SelectKeyGenerator` 插入前用 `nextval` 覆盖，请求值不生效。
//!
//! 部门、岗位带租户：另一租户用同一编号创建，MySQL 下同样主键冲突，原租户的行不变；PostgreSQL 下落在
//! 第二个租户自己的行上。
//!
//! 清理只动本轮的数据：fixture 标识带本轮唯一后缀，开始时不按旧前缀扫描删除；显式编号取运行时表内最大编号之后、
//! 确认未被占用的值。结束时部门、岗位随本轮建的两个租户按编号由 [`Fixture::cleanup_tenants`] 删除；字典是全局表，
//! 按本轮请求里的精确业务键（字典类型的 `type`，字典数据的 `dict_type` 加 `label`）删除，不按接口返回的编号删除。

mod common;

use axum::http::Method;
use common::{Fixture, TestApp, execute, is_postgres, query};
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};

/// 显式编号与表内现有最大编号之间留出的间隔，避开本轮之前自增或序列刚发出的值。
const ID_GAP: i64 = 1_000;

struct Session {
    tenant: String,
    auth: String,
}

impl Session {
    async fn create(&self, app: &TestApp, path: &str, body: Json) -> Json {
        app.send(
            Method::POST,
            &format!("/admin-api/system/{path}/create"),
            &[
                ("tenant-id", self.tenant.as_str()),
                ("Authorization", self.auth.as_str()),
            ],
            Some(&body),
        )
        .await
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

async fn super_admin(app: &TestApp, fixture: &Fixture, tenant: i64, username: &str) -> Session {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    login(app, tenant, username).await
}

fn id_of(body: &Json) -> i64 {
    assert_eq!(body["code"], 0, "{body}");
    let data = &body["data"];
    data.as_i64()
        .or_else(|| data.as_str().and_then(|value| value.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号：{body}"))
}

fn assert_system_error(body: &Json) {
    assert_eq!(
        (&body["code"], &body["msg"]),
        (&json!(500), &json!("系统异常")),
        "{body}"
    );
}

/// 按编号读出 `(名称列, 租户)`；全局表的租户为 `None`。
async fn row(
    db: &DatabaseConnection,
    table: &str,
    label: &str,
    id: i64,
) -> Option<(String, Option<i64>)> {
    let tenant = if matches!(table, "system_dept" | "system_post") {
        "tenant_id"
    } else {
        "CAST(NULL AS SIGNED)"
    };
    query(
        db,
        &format!(
            "SELECT {label} AS label, {tenant} AS tenant FROM {table} WHERE id = ? AND deleted = 0"
        ),
        vec![id.into()],
    )
    .await
    .first()
    .map(|row| {
        (
            row.try_get::<String>("", "label").unwrap(),
            row.try_get::<Option<i64>>("", "tenant").unwrap(),
        )
    })
}

/// 本轮发给字典接口的业务键：字典类型的 `type`，字典数据的 `(dict_type, label)`。请求发出前记下
/// （MySQL 主键冲突时没有落库，按键删除不到行也无妨），结束时按精确的键删除。
#[derive(Default)]
struct DictKeys {
    types: Vec<String>,
    data: Vec<(String, String)>,
}

impl DictKeys {
    fn record(&mut self, path: &str, body: &Json) {
        let text = |key: &str| body[key].as_str().unwrap().to_owned();
        match path {
            "dict-type" => self.types.push(text("type")),
            "dict-data" => self.data.push((text("dictType"), text("label"))),
            _ => {}
        }
    }

    /// 按精确业务键统计仍在库里的行（含逻辑删除）。
    async fn remaining(&self, db: &DatabaseConnection) -> i64 {
        let mut total = 0;
        for dict_type in &self.types {
            total += count(
                db,
                "SELECT COUNT(*) AS n FROM system_dict_type WHERE type = ?",
                vec![dict_type.clone().into()],
            )
            .await;
        }
        for (dict_type, label) in &self.data {
            total += count(
                db,
                "SELECT COUNT(*) AS n FROM system_dict_data WHERE dict_type = ? AND label = ?",
                vec![dict_type.clone().into(), label.clone().into()],
            )
            .await;
        }
        total
    }

    async fn cleanup(&self, db: &DatabaseConnection) {
        for (dict_type, label) in &self.data {
            execute(
                db,
                "DELETE FROM system_dict_data WHERE dict_type = ? AND label = ?",
                vec![dict_type.clone().into(), label.clone().into()],
            )
            .await;
        }
        for dict_type in &self.types {
            execute(
                db,
                "DELETE FROM system_dict_type WHERE type = ?",
                vec![dict_type.clone().into()],
            )
            .await;
        }
    }
}

async fn count(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(db, sql, values).await[0]
        .try_get::<i64>("", "n")
        .unwrap()
}

/// 取一个未被占用的编号：表内最大编号（含已逻辑删除的行）之后再隔 [`ID_GAP`]，并确认这一编号没有行。
async fn free_id(db: &DatabaseConnection, table: &str) -> i64 {
    let max = query(
        db,
        &format!("SELECT CAST(COALESCE(MAX(id), 0) AS SIGNED) AS m FROM {table}"),
        vec![],
    )
    .await[0]
        .try_get::<i64>("", "m")
        .unwrap();
    let id = max + ID_GAP;
    let taken = query(
        db,
        &format!("SELECT COUNT(*) AS n FROM {table} WHERE id = ?"),
        vec![id.into()],
    )
    .await[0]
        .try_get::<i64>("", "n")
        .unwrap();
    assert_eq!(taken, 0, "{table} 的编号 {id} 已被占用");
    id
}

/// 一种创建接口：路径、表、名称列，以及按本轮前缀与序号造出业务键各不相同的请求体。
struct Case {
    path: &'static str,
    table: &'static str,
    label: &'static str,
    body: fn(&str, &str) -> Json,
}

const CASES: [Case; 4] = [
    Case {
        path: "dept",
        table: "system_dept",
        label: "name",
        body: |_, name| json!({"name": name, "parentId": 0, "sort": 1, "status": 0}),
    },
    Case {
        path: "post",
        table: "system_post",
        label: "name",
        body: |_, name| json!({"name": name, "code": name, "sort": 1, "status": 0}),
    },
    Case {
        path: "dict-type",
        table: "system_dict_type",
        label: "name",
        body: |_, name| json!({"name": name, "type": name, "status": 0}),
    },
    Case {
        path: "dict-data",
        table: "system_dict_data",
        label: "label",
        body: |run, name| json!({"label": name, "value": name, "dictType": format!("{run}-type"), "sort": 1, "status": 0}),
    },
];

fn with_id(mut body: Json, id: Json) -> Json {
    body["id"] = id;
    body
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn create_keeps_request_id_like_java() {
    let app = TestApp::new().await;
    let postgres = is_postgres(&app.db);
    // 本轮唯一的 fixture 标识：租户名、字典业务键都由它派生，开始前只按精确名称确认没有同名数据
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .subsec_nanos();
    let fixture = Fixture::new(&format!(
        "eid-{:06x}",
        (nanos ^ std::process::id()) & 0xff_ffff
    ));
    let run = fixture.tag.clone();
    let dict_type = format!("{run}-type");
    assert_eq!(
        count(
            &app.db,
            "SELECT COUNT(*) AS n FROM system_tenant WHERE name IN (?, ?)",
            vec![format!("{run}-a").into(), format!("{run}-b").into()],
        )
        .await,
        0,
        "{run}：租户名已存在"
    );
    let mut dict_keys = DictKeys::default();
    let type_body = json!({"name": dict_type, "type": dict_type, "status": 0});
    dict_keys.record("dict-type", &type_body);
    assert_eq!(dict_keys.remaining(&app.db).await, 0, "{dict_type} 已存在");
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let admin_a = super_admin(&app, &fixture, tenant_a, "rusteida").await;
    let admin_b = super_admin(&app, &fixture, tenant_b, "rusteidb").await;

    // 字典数据要求字典类型存在且开启：先用不带编号的请求建好
    id_of(&admin_a.create(&app, "dict-type", type_body).await);

    for case in &CASES {
        let explicit = free_id(&app.db, case.table).await;
        let name = |suffix: &str| format!("{run}-{}-{suffix}", case.path);
        let body = |suffix: &str| (case.body)(&run, &name(suffix));
        // 部门、岗位按请求租户落库；字典是全局表
        let tenant_of = |tenant: i64| matches!(case.path, "dept" | "post").then_some(tenant);

        // 1. 非空编号
        let request = with_id(body("1"), json!(explicit));
        dict_keys.record(case.path, &request);
        let created = id_of(&admin_a.create(&app, case.path, request).await);
        assert_eq!(
            row(&app.db, case.table, case.label, created).await,
            Some((name("1"), tenant_of(tenant_a))),
            "{}：按返回的编号落库，租户取请求租户",
            case.path
        );
        if postgres {
            assert_ne!(created, explicit, "{}：PostgreSQL 取序列值", case.path);
            assert_eq!(
                row(&app.db, case.table, case.label, explicit).await,
                None,
                "{}：请求的编号上没有行",
                case.path
            );
        } else {
            assert_eq!(created, explicit, "{}：MySQL 照写请求的编号", case.path);
        }

        // 2. 同一编号、不同业务键
        let request = with_id(body("2"), json!(explicit));
        dict_keys.record(case.path, &request);
        let again = admin_a.create(&app, case.path, request).await;
        if postgres {
            let second = id_of(&again);
            assert!(
                second != explicit && second != created,
                "{}: {again}",
                case.path
            );
            assert_eq!(
                row(&app.db, case.table, case.label, second).await,
                Some((name("2"), tenant_of(tenant_a))),
                "{}",
                case.path
            );
        } else {
            assert_system_error(&again);
            let rows = count(
                &app.db,
                &format!(
                    "SELECT COUNT(*) AS n FROM {} WHERE {} = ?",
                    case.table, case.label
                ),
                vec![name("2").into()],
            )
            .await;
            assert_eq!(rows, 0, "{}：冲突时不落库", case.path);
        }

        // 3. 部门、岗位：另一租户用同一编号
        if matches!(case.path, "dept" | "post") {
            let other = admin_b
                .create(&app, case.path, with_id(body("b"), json!(explicit)))
                .await;
            if postgres {
                let other = id_of(&other);
                assert_ne!(other, explicit, "{}", case.path);
                assert_eq!(
                    row(&app.db, case.table, case.label, other).await,
                    Some((name("b"), Some(tenant_b))),
                    "{}：落在第二个租户自己的行上",
                    case.path
                );
                assert_eq!(
                    row(&app.db, case.table, case.label, explicit).await,
                    None,
                    "{}",
                    case.path
                );
            } else {
                assert_system_error(&other);
                assert_eq!(
                    row(&app.db, case.table, case.label, explicit).await,
                    Some((name("1"), Some(tenant_a))),
                    "{}：原租户的行不变",
                    case.path
                );
            }
        }

        // 4. 省略编号、显式 null、0：都由数据库生成
        for (suffix, request) in [
            ("3", body("3")),
            ("4", with_id(body("4"), Json::Null)),
            ("5", with_id(body("5"), json!(0))),
        ] {
            dict_keys.record(case.path, &request);
            let generated = id_of(&admin_a.create(&app, case.path, request).await);
            assert!(
                generated > 0 && generated != explicit,
                "{}-{suffix}: {generated}",
                case.path
            );
            assert_eq!(
                row(&app.db, case.table, case.label, generated).await,
                Some((name(suffix), tenant_of(tenant_a))),
                "{}-{suffix}",
                case.path
            );
        }
    }

    // 部门、岗位只在本轮两个租户下：按租户编号删除；字典按精确业务键删除，并确认删净
    dict_keys.cleanup(&app.db).await;
    assert_eq!(dict_keys.remaining(&app.db).await, 0);
    fixture
        .cleanup_tenants(&app.db, &[tenant_a, tenant_b])
        .await;
    for table in ["system_tenant", "system_dept", "system_post"] {
        let column = if table == "system_tenant" {
            "id"
        } else {
            "tenant_id"
        };
        assert_eq!(
            count(
                &app.db,
                &format!("SELECT COUNT(*) AS n FROM {table} WHERE {column} IN (?, ?)"),
                vec![tenant_a.into(), tenant_b.into()],
            )
            .await,
            0,
            "{table}"
        );
    }
}
