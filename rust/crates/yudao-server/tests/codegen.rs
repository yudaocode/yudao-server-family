//! 代码生成的真实 MySQL + Redis 集成测试。
//!
//! 在测试库里建一组探测表（类型、无主键、联合主键、大写表名、缺注释、视图、应排除的系统表名），
//! 读取的表结构与导入结果对照 `fixtures/codegen_mysql_meta.json`：该文件来自 Java（MyBatis Plus Generator
//! 3.5.18.1 + Connector/J + `CodegenBuilder`）读取同一批表（MySQL 8.4）的实际结果。生成代码逐字节与 Java
//! 一致由 `yudao-module-infra` 的 golden 单测覆盖，这里验证接口、落库与 zip。

mod common;

use std::collections::HashMap;
use std::io::Read;

use axum::http::{Method, StatusCode};
use common::{DATABASE_URL_ENV, Fixture, TestApp, build, execute, query};
use serde_json::{Value as Json, json};

const META: &str = include_str!("fixtures/codegen_mysql_meta.json");

const PROBE_DDL: &[&str] = &[
    "CREATE TABLE probe_types (
      id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',
      c_int int NOT NULL COMMENT '整数',
      c_int_unsigned int unsigned NULL COMMENT '无符号整数',
      c_mediumint mediumint NULL COMMENT '中整数',
      c_smallint smallint NULL COMMENT '小整数',
      c_tinyint tinyint NOT NULL DEFAULT 0 COMMENT '状态',
      c_tinyint1 tinyint(1) NULL COMMENT '布尔小整数',
      c_bool bool NULL COMMENT '布尔',
      c_bit1 bit(1) NOT NULL DEFAULT b'0' COMMENT '是否',
      c_bit8 bit(8) NULL COMMENT '位串',
      c_dec102 decimal(10,2) NULL COMMENT '金额 price',
      c_dec100 decimal(10,0) NULL COMMENT '十位',
      c_dec50 decimal(5,0) NULL COMMENT '五位',
      c_dec40 decimal(4,0) NULL COMMENT '四位',
      c_dec190 decimal(19,0) NULL COMMENT '十九位',
      c_num123 numeric(12,3) NULL COMMENT '数值',
      c_float float NULL COMMENT '单精度',
      c_double double NULL COMMENT '双精度',
      c_char char(10) NULL COMMENT '定长',
      c_varchar varchar(255) NOT NULL DEFAULT '' COMMENT '名字 \"双引号\" ''单引号''',
      c_tinytext tinytext NULL COMMENT '短文本',
      c_text text NULL COMMENT '内容 content',
      c_mediumtext mediumtext NULL COMMENT '中文本',
      c_longtext longtext NULL COMMENT '长文本',
      c_json json NULL COMMENT 'JSON',
      c_enum enum('a','b') NULL COMMENT '枚举 type',
      c_set set('x','y') NULL COMMENT '集合',
      c_date date NULL COMMENT '日期',
      c_datetime datetime NOT NULL COMMENT '创建时间',
      c_datetime3 datetime(3) NULL COMMENT '毫秒时间',
      c_timestamp timestamp NULL COMMENT '时间戳',
      c_time time NULL COMMENT '时刻',
      c_year year NULL COMMENT '年份',
      c_binary binary(16) NULL COMMENT '二进制',
      c_varbinary varbinary(32) NULL COMMENT '变长二进制',
      c_tinyblob tinyblob NULL COMMENT '小块',
      c_blob blob NULL COMMENT '块',
      c_mediumblob mediumblob NULL COMMENT '中块',
      c_longblob longblob NULL COMMENT '长块',
      USER_ID bigint NULL COMMENT '用户编号',
      userName varchar(30) NULL COMMENT '用户名',
      avatar_url varchar(255) NULL COMMENT '头像地址',
      cancel_reason varchar(255) NULL COMMENT '原因',
      memo varchar(255) NULL COMMENT '备注 memo',
      creator varchar(64) NULL DEFAULT '' COMMENT '创建者',
      create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
      updater varchar(64) NULL DEFAULT '' COMMENT '更新者',
      update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
      deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除',
      tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号',
      PRIMARY KEY (id)
    ) COMMENT = '类型探测表'",
    "CREATE TABLE probe_nopk (name varchar(20) NOT NULL COMMENT '名称', sort int NULL COMMENT '排序') COMMENT = '无主键\\r\\n两行'",
    "CREATE TABLE probe_nocomment (id bigint NOT NULL PRIMARY KEY COMMENT '编号')",
    "CREATE TABLE probe_blank (id bigint NOT NULL PRIMARY KEY COMMENT '  ') COMMENT = '  '",
    "CREATE TABLE probe_colnull (id bigint NOT NULL PRIMARY KEY COMMENT '编号', x int NULL) COMMENT = '字段缺注释'",
    "CREATE TABLE probe_multipk (a int NOT NULL COMMENT 'A', b int NOT NULL COMMENT 'B', PRIMARY KEY (a, b)) COMMENT = '联合主键'",
    "CREATE TABLE Probe_Upper (Id bigint NOT NULL PRIMARY KEY COMMENT '编号') COMMENT = '大写表名'",
    // 列表时按名排除的表
    "CREATE TABLE act_rust_it_cg (id int PRIMARY KEY COMMENT 'x') COMMENT = '工作流'",
    "CREATE TABLE QRTZ_RUST_IT_CG (id int PRIMARY KEY COMMENT 'x') COMMENT = '定时'",
    "CREATE TABLE hs_rust_it_cg (id int PRIMARY KEY COMMENT 'x') COMMENT = 'hs'",
    "CREATE TABLE rust_it_cg$x (id int PRIMARY KEY COMMENT 'x') COMMENT = 'dollar'",
    "CREATE VIEW probe_view AS SELECT id FROM probe_types",
];

const PROBE_TABLES: &[&str] = &[
    "probe_types",
    "probe_nopk",
    "probe_nocomment",
    "probe_blank",
    "probe_colnull",
    "probe_multipk",
    "Probe_Upper",
    "act_rust_it_cg",
    "QRTZ_RUST_IT_CG",
    "hs_rust_it_cg",
    "rust_it_cg$x",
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

    async fn get(&self, app: &TestApp, uri: &str) -> Json {
        app.get(uri, &self.headers()).await
    }

    async fn send(&self, app: &TestApp, method: Method, uri: &str, body: Option<Json>) -> Json {
        app.send(method, uri, &self.headers(), body.as_ref()).await
    }
}

async fn login(app: &TestApp, tenant_id: i64, username: &str, password: &str) -> Session {
    let tenant = tenant_id.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": username, "password": password}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    let access = body["data"]["accessToken"].as_str().unwrap();
    Session {
        auth: format!("Bearer {access}"),
        tenant,
    }
}

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

fn as_id(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|value| value.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号: {value}"))
}

fn error(body: &Json) -> (i64, String) {
    (
        body["code"].as_i64().unwrap(),
        body["msg"].as_str().unwrap_or_default().to_owned(),
    )
}

async fn drop_probe_tables(app: &TestApp) {
    execute(&app.db, "DROP VIEW IF EXISTS probe_view", vec![]).await;
    for table in PROBE_TABLES {
        execute(&app.db, &format!("DROP TABLE IF EXISTS `{table}`"), vec![]).await;
    }
}

async fn clean_codegen_rows(app: &TestApp) {
    let names: Vec<sea_orm::Value> = PROBE_TABLES.iter().map(|name| (*name).into()).collect();
    let marks = vec!["?"; names.len()].join(",");
    execute(
        &app.db,
        &format!(
            "DELETE FROM infra_codegen_column WHERE table_id IN \
             (SELECT id FROM (SELECT id FROM infra_codegen_table WHERE table_name IN ({marks})) t)"
        ),
        names.clone(),
    )
    .await;
    execute(
        &app.db,
        &format!("DELETE FROM infra_codegen_table WHERE table_name IN ({marks})"),
        names,
    )
    .await;
    execute(
        &app.db,
        "DELETE FROM infra_data_source_config WHERE name LIKE 'rust-it-cg%'",
        vec![],
    )
    .await;
}

/// 测试库连接串拆成 JDBC 地址（`host:port/db`）、用户名、密码。
fn test_database() -> (String, String, String) {
    let url = std::env::var(DATABASE_URL_ENV).unwrap();
    let rest = url.strip_prefix("mysql://").expect("测试库须为 MySQL");
    let (credentials, address) = rest.rsplit_once('@').unwrap();
    let (user, password) = credentials.split_once(':').unwrap();
    let address = address
        .split_once('?')
        .map_or(address, |(address, _)| address);
    let decode = |text: &str| {
        percent_encoding::percent_decode_str(text)
            .decode_utf8_lossy()
            .into_owned()
    };
    (address.to_owned(), decode(user), decode(password))
}

/// 把 Java 导入结果与接口返回的字段逐项比较（示例值随机，只比较是否有值）。
fn assert_columns_match(table: &str, expected: &Json, actual: &Json, first_is_primary: bool) {
    let expected = expected.as_array().unwrap();
    let actual = actual.as_array().unwrap();
    assert_eq!(expected.len(), actual.len(), "{table} 字段数");
    for (index, (e, a)) in expected.iter().zip(actual).enumerate() {
        for key in [
            "columnName",
            "dataType",
            "columnComment",
            "nullable",
            "ordinalPosition",
            "javaType",
            "javaField",
            "createOperation",
            "updateOperation",
            "listOperation",
            "listOperationCondition",
            "listOperationResult",
            "htmlType",
        ] {
            assert_eq!(e[key], a[key], "{table}.{} 的 {key}", e["columnName"]);
        }
        let primary = e["primaryKey"].as_bool().unwrap() || (first_is_primary && index == 0);
        assert_eq!(
            a["primaryKey"], primary,
            "{table}.{} primaryKey",
            e["columnName"]
        );
        assert_eq!(
            e["exampleSet"].as_bool().unwrap(),
            !a["example"].is_null(),
            "{table}.{} example: {}",
            e["columnName"],
            a["example"]
        );
        assert_eq!(a["dictType"], "", "{table}.{} dictType", e["columnName"]);
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn codegen_end_to_end() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("cg");
    fixture.cleanup(&app.db).await;
    clean_codegen_rows(&app).await;
    drop_probe_tables(&app).await;
    for ddl in PROBE_DDL {
        execute(&app.db, ddl, vec![]).await;
    }
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let user_id = fixture
        .user(&app.db, tenant, "rustcgadmin", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user_id, role).await;
    let admin = login(&app, tenant, "rustcgadmin", "pass1234").await;
    fixture
        .user(&app.db, tenant, "rustcgplain", "pass1234", 0)
        .await;
    let plain = login(&app, tenant, "rustcgplain", "pass1234").await;
    let meta: Vec<Json> = serde_json::from_str(META).unwrap();
    let expected: HashMap<&str, &Json> = meta
        .iter()
        .map(|table| (table["name"].as_str().unwrap(), table))
        .collect();

    // ---------- 权限 ----------
    for uri in [
        "/admin-api/infra/codegen/table/page",
        "/admin-api/infra/codegen/db/table/list?dataSourceConfigId=0",
    ] {
        let body = plain.get(&app, uri).await;
        assert_eq!(body["code"], 403, "{uri}: {body}");
    }

    // ---------- 数据库表列表 ----------
    let body = admin
        .get(
            &app,
            "/admin-api/infra/codegen/db/table/list?dataSourceConfigId=0",
        )
        .await;
    let tables = ok(&body).as_array().unwrap().clone();
    let names: Vec<&str> = tables.iter().map(|t| t["name"].as_str().unwrap()).collect();
    let mut sorted = names.clone();
    sorted.sort();
    assert_eq!(names, sorted, "按表名（Java String 序）排序");
    for table in &meta {
        let name = table["name"].as_str().unwrap();
        let row = tables
            .iter()
            .find(|t| t["name"] == name)
            .unwrap_or_else(|| panic!("缺少 {name}"));
        assert_eq!(row["comment"], table["comment"], "{name} 注释");
    }
    for name in [
        "act_rust_it_cg",
        "QRTZ_RUST_IT_CG",
        "hs_rust_it_cg",
        "rust_it_cg$x",
        "probe_view",
    ] {
        assert!(!names.contains(&name), "{name} 应被排除");
    }
    // name / comment 子串过滤（区分大小写）
    let body = admin
        .get(
            &app,
            "/admin-api/infra/codegen/db/table/list?dataSourceConfigId=0&name=probe_&comment=%E4%B8%BB%E9%94%AE",
        )
        .await;
    let filtered: Vec<&str> = ok(&body)
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["name"].as_str().unwrap())
        .collect();
    assert_eq!(filtered, ["probe_multipk", "probe_nopk"]);
    let body = admin
        .get(
            &app,
            "/admin-api/infra/codegen/db/table/list?dataSourceConfigId=0&name=PROBE_",
        )
        .await;
    assert_eq!(ok(&body), &json!([]));
    let body = admin
        .get(&app, "/admin-api/infra/codegen/db/table/list")
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数缺失:dataSourceConfigId".into())
    );
    // 数据源不存在：Java Assert.notNull，系统异常
    let body = admin
        .get(
            &app,
            "/admin-api/infra/codegen/db/table/list?dataSourceConfigId=99999999",
        )
        .await;
    assert_eq!(body["code"], 500, "{body}");

    // ---------- 导入：校验 ----------
    let create = "/admin-api/infra/codegen/create-list";
    let body = admin
        .send(
            &app,
            Method::POST,
            create,
            Some(json!({"dataSourceConfigId": 0})),
        )
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:表名数组不能为空".into())
    );
    let body = admin
        .send(
            &app,
            Method::POST,
            create,
            Some(json!({"dataSourceConfigId": 0, "tableNames": []})),
        )
        .await;
    assert_eq!(ok(&body), &json!([]));
    for (table, expected_error) in [
        (
            "probe_not_exists",
            (1_001_004_001, "导入的表不存在".to_owned()),
        ),
        ("probe_view", (1_001_004_001, "导入的表不存在".to_owned())),
        (
            "probe_nocomment",
            (1_001_004_008, "数据库的表注释未填写".to_owned()),
        ),
        (
            "probe_blank",
            (1_001_004_008, "数据库的表注释未填写".to_owned()),
        ),
        (
            "probe_colnull",
            (1_001_004_009, "数据库的表字段(x)注释未填写".to_owned()),
        ),
    ] {
        let body = admin
            .send(
                &app,
                Method::POST,
                create,
                Some(json!({"dataSourceConfigId": 0, "tableNames": ["probe_multipk", table]})),
            )
            .await;
        assert_eq!(error(&body), expected_error, "{table}");
    }
    // 事务：前一张表也回滚
    assert!(
        query(
            &app.db,
            "SELECT id FROM infra_codegen_table WHERE table_name = 'probe_multipk'",
            vec![]
        )
        .await
        .is_empty()
    );

    // ---------- 导入 ----------
    let body = admin
        .send(&app, Method::POST, create, Some(json!({"dataSourceConfigId": "0", "tableNames": ["probe_types", "probe_nopk", "probe_multipk", "PROBE_UPPER"]})))
        .await;
    let ids: Vec<i64> = ok(&body).as_array().unwrap().iter().map(as_id).collect();
    assert_eq!(ids.len(), 4);
    let body = admin
        .send(
            &app,
            Method::POST,
            create,
            Some(json!({"dataSourceConfigId": 0, "tableNames": ["probe_types"]})),
        )
        .await;
    assert_eq!(error(&body), (1_001_004_002, "表定义已经存在".into()));
    let mut details = Vec::new();
    for (id, name) in ids
        .iter()
        .zip(["probe_types", "probe_nopk", "probe_multipk", "Probe_Upper"])
    {
        let body = admin
            .get(
                &app,
                &format!("/admin-api/infra/codegen/detail?tableId={id}"),
            )
            .await;
        let detail = ok(&body).clone();
        let table = &detail["table"];
        let e = expected[name];
        for key in [
            "tableName",
            "tableComment",
            "moduleName",
            "businessName",
            "className",
            "classComment",
            "templateType",
        ] {
            assert_eq!(table[key], e["table"][key], "{name} 的 {key}");
        }
        assert_eq!(table["scene"], 1);
        assert_eq!(table["frontType"], 20);
        assert_eq!(table["dataSourceConfigId"], 0);
        assert_eq!(table["author"], "rust-it-cg-nick");
        assert!(table["parentMenuId"].is_null() && table["remark"].is_null());
        assert!(table["createTime"].is_i64() && table["updateTime"].is_i64());
        assert_columns_match(
            name,
            &e["columns"],
            &detail["columns"],
            name == "probe_nopk",
        );
        details.push(detail);
    }
    let row = &query(
        &app.db,
        "SELECT creator, updater FROM infra_codegen_table WHERE id = ?",
        vec![ids[0].into()],
    )
    .await[0];
    assert_eq!(
        row.try_get::<Option<String>>("", "creator").unwrap(),
        Some(user_id.to_string())
    );
    // 已导入的表不再出现在数据库表列表里
    let body = admin
        .get(
            &app,
            "/admin-api/infra/codegen/db/table/list?dataSourceConfigId=0&name=probe_",
        )
        .await;
    let remaining: Vec<&str> = ok(&body)
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["name"].as_str().unwrap())
        .collect();
    assert_eq!(
        remaining,
        ["probe_blank", "probe_colnull", "probe_nocomment"]
    );

    // detail：不存在时 {table:null, columns:[]}
    let body = admin
        .get(&app, "/admin-api/infra/codegen/detail?tableId=99999999")
        .await;
    assert_eq!(ok(&body), &json!({"table": null, "columns": []}));

    // ---------- 列表、分页 ----------
    let body = admin
        .get(
            &app,
            "/admin-api/infra/codegen/table/list?dataSourceConfigId=0",
        )
        .await;
    let listed: Vec<i64> = ok(&body)
        .as_array()
        .unwrap()
        .iter()
        .map(|t| as_id(&t["id"]))
        .collect();
    assert!(ids.iter().all(|id| listed.contains(id)));
    let now = chrono::Local::now().naive_local();
    let begin = (now - chrono::Duration::hours(1)).format("%Y-%m-%d %H:%M:%S");
    let end = (now + chrono::Duration::hours(1)).format("%Y-%m-%d %H:%M:%S");
    let body = admin
        .get(
            &app,
            &format!(
                "/admin-api/infra/codegen/table/page?pageNo=1&pageSize=10&tableName=probe_&tableComment=%E4%B8%BB%E9%94%AE&createTime%5B0%5D={}&createTime%5B1%5D={}",
                common::encode(&begin.to_string()),
                common::encode(&end.to_string())
            ),
        )
        .await;
    let page = ok(&body);
    assert_eq!(page["total"], 2, "{page}");
    let body = admin
        .get(
            &app,
            "/admin-api/infra/codegen/table/page?className=Upper&createTime%5B0%5D=2000-01-01%2000:00:00&createTime%5B1%5D=2000-01-02%2000:00:00",
        )
        .await;
    assert_eq!(ok(&body)["total"], 0);
    let body = admin
        .get(&app, "/admin-api/infra/codegen/table/page?pageSize=201")
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:每页条数最大值为 200".into())
    );

    // ---------- 预览、下载（单表） ----------
    let types_id = ids[0];
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/preview?tableId={types_id}"),
        )
        .await;
    let files = ok(&body).as_array().unwrap().clone();
    let paths: Vec<&str> = files
        .iter()
        .map(|f| f["filePath"].as_str().unwrap())
        .collect();
    let java = "yudao-module-probe/src/main/java/cn/iocoder/yudao/module/probe";
    assert_eq!(
        paths,
        [
            format!("{java}/controller/admin/types/vo/TypesPageReqVO.java"),
            format!("{java}/controller/admin/types/vo/TypesRespVO.java"),
            format!("{java}/controller/admin/types/vo/TypesSaveReqVO.java"),
            format!("{java}/controller/admin/types/TypesController.java"),
            format!("{java}/dal/dataobject/types/TypesDO.java"),
            format!("{java}/dal/mysql/types/TypesMapper.java"),
            "yudao-module-probe/src/main/resources/mapper/types/TypesMapper.xml".to_owned(),
            format!("{java}/service/types/TypesServiceImpl.java"),
            format!("{java}/service/types/TypesService.java"),
            format!("{java}/enums/ErrorCodeConstants_手动操作.java"),
            "sql/sql.sql".to_owned(),
            "yudao-ui-admin-vue3/src/views/probe/types/index.vue".to_owned(),
            "yudao-ui-admin-vue3/src/views/probe/types/TypesForm.vue".to_owned(),
            "yudao-ui-admin-vue3/src/api/probe/types/index.ts".to_owned(),
        ]
    );
    let code = |suffix: &str| {
        files
            .iter()
            .find(|f| f["filePath"].as_str().unwrap().ends_with(suffix))
            .unwrap()["code"]
            .as_str()
            .unwrap()
            .to_owned()
    };
    let do_code = code("TypesDO.java");
    assert!(do_code.contains("@TableName(\"probe_types\")"), "{do_code}");
    assert!(
        do_code.contains("private Integer cTinyint;"),
        "Byte 应转为 Integer"
    );
    assert!(do_code.contains("private BigDecimal cDec102;"));
    assert!(
        do_code.contains("名字 “双引号“ ‘单引号‘"),
        "注释引号替换（左右都换成左引号）"
    );
    // 主库是 MySQL：菜单 SQL 走 MySQL 分支
    let sql = code("sql/sql.sql");
    assert!(
        sql.contains("SELECT @parentId := LAST_INSERT_ID();"),
        "{sql}"
    );
    assert!(sql.contains("'probe:types:query'"));

    let (status, headers, bytes) = app
        .raw(build(
            Method::GET,
            &format!("/admin-api/infra/codegen/download?tableId={types_id}"),
            &admin.headers(),
            None,
        ))
        .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(headers["content-type"], "application/zip");
    assert_eq!(headers["x-content-type-options"], "nosniff");
    assert_eq!(
        headers["content-disposition"],
        "attachment;filename=\"codegen.zip\";filename*=UTF-8''codegen.zip"
    );
    let mut archive = zip::ZipArchive::new(std::io::Cursor::new(bytes)).unwrap();
    assert_eq!(archive.len(), files.len());
    for (index, file) in files.iter().enumerate() {
        let mut entry = archive.by_index(index).unwrap();
        assert_eq!(entry.name().unwrap(), file["filePath"].as_str().unwrap());
        assert!(!entry.is_dir());
        assert_eq!(entry.compression(), zip::CompressionMethod::Deflated);
        let mut content = String::new();
        entry.read_to_string(&mut content).unwrap();
        assert_eq!(content, file["code"].as_str().unwrap());
    }
    // 出错时是 JSON
    let body = admin
        .get(&app, "/admin-api/infra/codegen/download?tableId=99999999")
        .await;
    assert_eq!(error(&body), (1_001_004_004, "表定义不存在".into()));
    let body = admin
        .get(&app, "/admin-api/infra/codegen/preview?tableId=99999999")
        .await;
    assert_eq!(error(&body).0, 1_001_004_004);

    // ---------- 更新：校验与 NOT_NULL 策略 ----------
    let update = "/admin-api/infra/codegen/update";
    let mut table = details[0]["table"].clone();
    let mut columns = details[0]["columns"].clone();
    table["moduleName"] = json!("Probe");
    let body = admin
        .send(
            &app,
            Method::PUT,
            update,
            Some(json!({"table": table, "columns": columns})),
        )
        .await;
    assert_eq!(body["code"], 400, "{body}");
    table["moduleName"] = json!("probe");
    // 管理后台场景必须有上级菜单
    let body = admin
        .send(
            &app,
            Method::PUT,
            update,
            Some(json!({"table": table, "columns": columns})),
        )
        .await;
    assert_eq!(
        error(&body),
        (
            400,
            "请求参数不正确:上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段".into()
        )
    );
    table["parentMenuId"] = json!(2);
    table["remark"] = json!("备注");
    table["templateType"] = json!(10);
    // 前端多传的字段忽略；勾选框提交字符串 "true"/"false"
    table["isParentMenuIdValid"] = json!(true);
    table["genPath"] = json!("/");
    columns[1]["listOperation"] = json!("false");
    columns[1]["htmlType"] = json!("select");
    columns[1]["dictType"] = json!("common_status");
    columns[1]["example"] = Json::Null;
    let body = admin
        .send(
            &app,
            Method::PUT,
            update,
            Some(json!({"table": table, "columns": columns})),
        )
        .await;
    assert_eq!(ok(&body), true);
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/detail?tableId={types_id}"),
        )
        .await;
    let detail = ok(&body);
    assert_eq!(detail["table"]["parentMenuId"], 2);
    assert_eq!(detail["table"]["remark"], "备注");
    assert_eq!(detail["table"]["templateType"], 10);
    assert_eq!(detail["columns"][1]["listOperation"], false);
    assert_eq!(detail["columns"][1]["htmlType"], "select");
    assert_eq!(detail["columns"][1]["dictType"], "common_status");
    // example 为 null：不更新
    assert_eq!(
        detail["columns"][1]["example"],
        details[0]["columns"][1]["example"]
    );
    // 主表没有子表
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/preview?tableId={types_id}"),
        )
        .await;
    assert_eq!(
        error(&body),
        (1_001_004_012, "主表生成代码失败，原因：它没有子表".into())
    );

    // ---------- 主子表 ----------
    let nopk_id = ids[1];
    let mut sub = details[1]["table"].clone();
    let sub_columns = details[1]["columns"].clone();
    let join_column = as_id(&sub_columns[1]["id"]);
    sub["templateType"] = json!(15);
    sub["parentMenuId"] = json!(2);
    sub["masterTableId"] = json!(99_999_999);
    sub["subJoinColumnId"] = json!(join_column);
    sub["subJoinMany"] = json!("true");
    let body = admin
        .send(
            &app,
            Method::PUT,
            update,
            Some(json!({"table": sub, "columns": sub_columns})),
        )
        .await;
    assert_eq!(
        error(&body),
        (1_001_004_010, "主表(id=99999999)定义不存在，请检查".into())
    );
    sub["masterTableId"] = json!(types_id);
    sub["subJoinColumnId"] = json!(88_888_888);
    let body = admin
        .send(
            &app,
            Method::PUT,
            update,
            Some(json!({"table": sub, "columns": sub_columns})),
        )
        .await;
    assert_eq!(
        error(&body),
        (
            1_001_004_011,
            "子表的字段(id=88888888)不存在，请检查".into()
        )
    );
    sub["subJoinColumnId"] = json!(join_column);
    let body = admin
        .send(
            &app,
            Method::PUT,
            update,
            Some(json!({"table": sub, "columns": sub_columns})),
        )
        .await;
    assert_eq!(ok(&body), true);
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/preview?tableId={types_id}"),
        )
        .await;
    let paths: Vec<String> = ok(&body)
        .as_array()
        .unwrap()
        .iter()
        .map(|f| f["filePath"].as_str().unwrap().to_owned())
        .collect();
    for expected_path in [
        format!("{java}/dal/dataobject/types/NopkDO.java"),
        format!("{java}/dal/mysql/types/NopkMapper.java"),
        "yudao-ui-admin-vue3/src/views/probe/types/components/NopkForm.vue".to_owned(),
    ] {
        assert!(paths.contains(&expected_path), "{expected_path}: {paths:?}");
    }
    // 子表的关联字段被删掉后生成失败（占位符是子表编号）
    execute(
        &app.db,
        "UPDATE infra_codegen_table SET sub_join_column_id = 77777777 WHERE id = ?",
        vec![nopk_id.into()],
    )
    .await;
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/preview?tableId={types_id}"),
        )
        .await;
    assert_eq!(
        error(&body),
        (
            1_001_004_011,
            format!("子表的字段(id={nopk_id})不存在，请检查")
        )
    );

    // ---------- 同步 ----------
    let sync = |id: i64| format!("/admin-api/infra/codegen/sync-from-db?tableId={id}");
    let upper_id = ids[3];
    let before: Vec<i64> = details[3]["columns"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| as_id(&c["id"]))
        .collect();
    // 排序从 1 开始、比较从 0 开始：每次都全量重建
    let body = admin.send(&app, Method::PUT, &sync(upper_id), None).await;
    assert_eq!(ok(&body), true);
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/detail?tableId={upper_id}"),
        )
        .await;
    let after = ok(&body)["columns"].as_array().unwrap().clone();
    assert_eq!(after.len(), 1);
    assert_ne!(as_id(&after[0]["id"]), before[0]);
    assert_eq!(after[0]["ordinalPosition"], 1);
    // 手工把排序改成从 0 开始后，库表无变化即「不存在改变」
    execute(
        &app.db,
        "UPDATE infra_codegen_column SET ordinal_position = ordinal_position - 1 WHERE table_id = ? AND deleted = 0",
        vec![upper_id.into()],
    )
    .await;
    let body = admin.send(&app, Method::PUT, &sync(upper_id), None).await;
    assert_eq!(error(&body), (1_001_004_007, "同步失败，不存在改变".into()));
    // 新增字段后同步：只补新字段
    execute(
        &app.db,
        "ALTER TABLE Probe_Upper ADD COLUMN cover_image varchar(255) NULL COMMENT '封面'",
        vec![],
    )
    .await;
    let body = admin.send(&app, Method::PUT, &sync(upper_id), None).await;
    assert_eq!(ok(&body), true);
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/detail?tableId={upper_id}"),
        )
        .await;
    let synced = ok(&body)["columns"].as_array().unwrap().clone();
    assert_eq!(synced.len(), 2);
    assert_eq!(synced[0]["ordinalPosition"], 0);
    assert_eq!(synced[1]["columnName"], "cover_image");
    assert_eq!(synced[1]["htmlType"], "imageUpload");
    assert_eq!(synced[1]["ordinalPosition"], 1);
    // 同步时库表缺注释
    execute(
        &app.db,
        "ALTER TABLE Probe_Upper ADD COLUMN no_comment int NULL",
        vec![],
    )
    .await;
    let body = admin.send(&app, Method::PUT, &sync(upper_id), None).await;
    assert_eq!(
        error(&body),
        (1_001_004_009, "数据库的表字段(no_comment)注释未填写".into())
    );
    let body = admin.send(&app, Method::PUT, &sync(99_999_999), None).await;
    assert_eq!(error(&body).0, 1_001_004_004);

    // ---------- 其它数据源 ----------
    let (address, username, password) = test_database();
    let jdbc = format!("jdbc:mysql://{address}?useSSL=false");
    let body = admin
        .send(&app, Method::POST, "/admin-api/infra/data-source-config/create", Some(json!({"name": "rust-it-cg-ds", "url": jdbc, "username": username, "password": password})))
        .await;
    let ds_id = as_id(ok(&body));
    let body = admin
        .get(
            &app,
            &format!(
                "/admin-api/infra/codegen/db/table/list?dataSourceConfigId={ds_id}&name=probe_"
            ),
        )
        .await;
    // 另一个数据源下尚未导入任何表
    let listed: Vec<&str> = ok(&body)
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["name"].as_str().unwrap())
        .collect();
    assert_eq!(
        listed,
        [
            "probe_blank",
            "probe_colnull",
            "probe_multipk",
            "probe_nocomment",
            "probe_nopk",
            "probe_types"
        ]
    );
    let body = admin
        .send(
            &app,
            Method::POST,
            create,
            Some(json!({"dataSourceConfigId": ds_id, "tableNames": ["probe_multipk"]})),
        )
        .await;
    let ds_table = as_id(&ok(&body)[0]);
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/detail?tableId={ds_table}"),
        )
        .await;
    assert_eq!(ok(&body)["table"]["dataSourceConfigId"], ds_id);
    assert_columns_match(
        "probe_multipk",
        &expected["probe_multipk"]["columns"],
        &ok(&body)["columns"],
        false,
    );
    // 非 MySQL 数据源：读取表结构为系统异常
    execute(
        &app.db,
        "UPDATE infra_data_source_config SET url = 'jdbc:postgresql://127.0.0.1:5432/x' WHERE id = ?",
        vec![ds_id.into()],
    )
    .await;
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/db/table/list?dataSourceConfigId={ds_id}"),
        )
        .await;
    assert_eq!(body["code"], 500, "{body}");
    // 生成时按数据源地址取数据库类型：PostgreSQL 分支的菜单 SQL
    let body = admin
        .get(
            &app,
            &format!("/admin-api/infra/codegen/preview?tableId={ds_table}"),
        )
        .await;
    let sql = ok(&body)
        .as_array()
        .unwrap()
        .iter()
        .find(|f| f["filePath"] == "sql/sql.sql")
        .unwrap()["code"]
        .as_str()
        .unwrap()
        .to_owned();
    assert!(sql.contains("v_parent_id := lastval();"), "{sql}");
    assert!(
        !sql.contains("SELECT @parentId := LAST_INSERT_ID();"),
        "{sql}"
    );

    // ---------- 删除 ----------
    let body = admin
        .send(
            &app,
            Method::DELETE,
            "/admin-api/infra/codegen/delete?tableId=99999999",
            None,
        )
        .await;
    assert_eq!(error(&body).0, 1_001_004_004);
    let body = admin
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/infra/codegen/delete?tableId={upper_id}"),
            None,
        )
        .await;
    assert_eq!(ok(&body), true);
    let alive = |id: i64| {
        let db = app.db.clone();
        async move {
            query(
                &db,
                "SELECT (SELECT COUNT(*) FROM infra_codegen_table WHERE id = ? AND deleted = 0) AS t, \
                 (SELECT COUNT(*) FROM infra_codegen_column WHERE table_id = ? AND deleted = 0) AS c",
                vec![id.into(), id.into()],
            )
            .await[0]
                .try_get::<i64>("", "t")
                .unwrap()
                + query(
                    &db,
                    "SELECT COUNT(*) AS c FROM infra_codegen_column WHERE table_id = ? AND deleted = 0",
                    vec![id.into()],
                )
                .await[0]
                    .try_get::<i64>("", "c")
                    .unwrap()
        }
    };
    assert_eq!(alive(upper_id).await, 0);
    let body = admin
        .send(
            &app,
            Method::DELETE,
            &format!(
                "/admin-api/infra/codegen/delete-list?tableIds={},{},{ds_table},99999999",
                ids[0], ids[1]
            ),
            None,
        )
        .await;
    assert_eq!(ok(&body), true);
    for id in [ids[0], ids[1], ds_table] {
        assert_eq!(alive(id).await, 0, "{id}");
    }
    assert!(alive(ids[2]).await > 0);
    let body = admin
        .send(
            &app,
            Method::DELETE,
            "/admin-api/infra/codegen/delete-list",
            None,
        )
        .await;
    assert_eq!(error(&body), (400, "请求参数缺失:tableIds".into()));

    clean_codegen_rows(&app).await;
    drop_probe_tables(&app).await;
    fixture.cleanup(&app.db).await;
}
