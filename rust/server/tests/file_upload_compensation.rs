//! 外置存储（LOCAL）登记失败与同日同名并发上传：一方登记失败时，另一方已写入、正在登记的
//! 同一对象应保留。只需要 `YUDAO_TEST_DATABASE_URL` / `YUDAO_TEST_REDIS_URL`。
//!
//! 交错用数据库锁固定：临时触发器让乙（内容长度 [`SLOW_LEN`]）的 `infra_file` 插入去锁闸门表的行，
//! 测试连接先持有这把锁，确认乙的插入正在等它（此时乙已写完存储）后再让甲（[`FAIL_LEN`]，触发器直接
//! 报错）上传、登记失败，最后放行乙。

mod common;

use std::time::Duration;

use axum::body::Body;
use axum::http::{Method, Request, StatusCode, header};
use common::{SEED_ADMIN, SEED_TENANT_ID, TestApp, execute, query};
use sea_orm::{
    ConnectionTrait, DatabaseConnection, DatabaseTransaction, Statement, TransactionTrait,
};
use serde_json::{Value as Json, json};

const DOMAIN: &str = "http://127.0.0.1:48080";
const TAG: &str = "rust-fcomp";
const GATE_TABLE: &str = "rust_it_file_gate";
const TRIGGER: &str = "rust_it_file_comp";

/// 1x1 PNG；末尾追加的字节不影响类型识别，用长度区分甲乙。
const PNG: &[u8] = &[
    0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x06, 0x00, 0x00, 0x00, 0x1F, 0x15, 0xC4,
    0x89, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9C, 0x63, 0xF8, 0xCF, 0xC0, 0xF0,
    0x1F, 0x00, 0x05, 0x00, 0x01, 0xFF, 0x89, 0x99, 0x3D, 0x1D, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45,
    0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
];
/// 甲：登记直接失败。
const FAIL_LEN: usize = PNG.len() + 1;
/// 乙：登记先等闸门。
const SLOW_LEN: usize = PNG.len() + 2;

/// 成功的那方等闸门后登记成功；两方都失败的场景里乙等闸门后同样失败。
const RACE_NAME: &str = "竞态.png";
const BOTH_FAIL_NAME: &str = "双失败.png";
const SEQUENTIAL_NAME: &str = "顺序.png";

fn content(len: usize) -> Vec<u8> {
    let mut bytes = PNG.to_vec();
    bytes.resize(len, b'x');
    bytes
}

#[derive(Clone)]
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
}

async fn login(app: &TestApp) -> Session {
    let tenant = SEED_TENANT_ID.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": SEED_ADMIN.0, "password": SEED_ADMIN.1}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    Session {
        tenant,
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    }
}

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

async fn upload(app: &TestApp, session: &Session, name: &str, bytes: &[u8]) -> Json {
    let boundary = "----rustfcompboundary";
    let mut body = Vec::new();
    body.extend_from_slice(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        )
        .as_bytes(),
    );
    body.extend_from_slice(bytes);
    body.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
    let request = Request::post("/admin-api/infra/file/upload")
        .header("tenant-id", &session.tenant)
        .header(header::AUTHORIZATION, &session.auth)
        .header(
            header::CONTENT_TYPE,
            format!("multipart/form-data; boundary={boundary}"),
        )
        .body(Body::from(body))
        .unwrap();
    app.call(request).await
}

async fn alive_count(db: &DatabaseConnection, config_id: i64, path: &str) -> i64 {
    common::get_int(
        &query(
            db,
            "SELECT COUNT(*) AS n FROM infra_file WHERE config_id = ? AND path = ? AND deleted = 0",
            vec![config_id.into(), path.into()],
        )
        .await[0],
        "n",
    )
    .unwrap()
}

/// 经本服务的 `/get/` 下载，返回内容；404 为 `None`。
async fn download(app: &TestApp, url: &str) -> Option<Vec<u8>> {
    let path = url.strip_prefix(DOMAIN).expect("本服务代理的地址");
    let (status, headers, bytes) = app
        .raw(Request::get(path).body(Body::empty()).unwrap())
        .await;
    if status == StatusCode::NOT_FOUND {
        return None;
    }
    assert_eq!(status, StatusCode::OK);
    let kind = headers[header::CONTENT_TYPE].to_str().unwrap();
    assert!(!kind.starts_with("application/json"), "{kind}: {bytes:?}");
    Some(bytes)
}

/// 乙的登记等闸门行锁，甲的登记直接失败；两方都失败的文件名在乙等到锁之后同样失败。
async fn create_trigger(db: &DatabaseConnection, config_id: i64) {
    drop_trigger(db).await;
    let names = format!("'{RACE_NAME}', '{BOTH_FAIL_NAME}', '{SEQUENTIAL_NAME}'");
    let mine = format!("NEW.config_id = {config_id} AND NEW.name IN ({names})");
    if common::is_postgres(db) {
        db.execute_unprepared(&format!(
            "CREATE FUNCTION {TRIGGER}_fn() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN \
             IF {mine} AND NEW.size = {SLOW_LEN} THEN \
               PERFORM 1 FROM {GATE_TABLE} WHERE id = 1 FOR UPDATE; END IF; \
             IF {mine} AND (NEW.size = {FAIL_LEN} OR NEW.name = '{BOTH_FAIL_NAME}') THEN \
               RAISE EXCEPTION 'rust-it {TRIGGER}'; END IF; \
             RETURN NEW; END $$"
        ))
        .await
        .unwrap();
        db.execute_unprepared(&format!(
            "CREATE TRIGGER {TRIGGER} BEFORE INSERT ON infra_file FOR EACH ROW EXECUTE FUNCTION {TRIGGER}_fn()"
        ))
        .await
        .unwrap();
    } else {
        db.execute_unprepared(&format!(
            "CREATE TRIGGER {TRIGGER} BEFORE INSERT ON infra_file FOR EACH ROW BEGIN \
             DECLARE gate INT; \
             IF {mine} AND NEW.size = {SLOW_LEN} THEN \
               SELECT id INTO gate FROM {GATE_TABLE} WHERE id = 1 FOR UPDATE; END IF; \
             IF {mine} AND (NEW.size = {FAIL_LEN} OR NEW.name = '{BOTH_FAIL_NAME}') THEN \
               SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'rust-it {TRIGGER}'; END IF; \
             END"
        ))
        .await
        .unwrap();
    }
}

async fn drop_trigger(db: &DatabaseConnection) {
    common::drop_fail_trigger(db, TRIGGER, "infra_file").await;
}

/// 在独立连接的事务里锁住闸门行，返回连接池、事务与该连接的编号。提交事务即放行。
async fn hold_gate() -> (DatabaseConnection, DatabaseTransaction, i64) {
    let db = common::connect().await;
    let backend = db.get_database_backend();
    let txn = db.begin().await.unwrap();
    let id_sql = if common::is_postgres(&db) {
        "SELECT CAST(pg_backend_pid() AS BIGINT) AS id"
    } else {
        "SELECT CAST(CONNECTION_ID() AS SIGNED) AS id"
    };
    let holder: i64 = txn
        .query_one_raw(Statement::from_string(backend, id_sql))
        .await
        .unwrap()
        .unwrap()
        .try_get("", "id")
        .unwrap();
    let locked = txn
        .query_one_raw(Statement::from_string(
            backend,
            format!("SELECT id FROM {GATE_TABLE} WHERE id = 1 FOR UPDATE"),
        ))
        .await
        .unwrap();
    assert!(locked.is_some(), "闸门行不存在");
    (db, txn, holder)
}

/// 等到有会话正在等 `holder` 持有的闸门锁（只有乙的登记会去锁闸门行），最多 10 秒。MySQL 不按语句
/// 文本过滤：等待发生在触发器里时，等待方线程的 `PROCESSLIST_INFO` 不一定是这条插入。
async fn wait_insert_blocked(db: &DatabaseConnection, holder: i64) {
    let sql = if common::is_postgres(db) {
        "SELECT COUNT(*) AS n FROM pg_stat_activity \
         WHERE CAST(? AS INTEGER) = ANY(pg_blocking_pids(pid)) AND query LIKE '%infra_file%'"
    } else {
        "SELECT COUNT(*) AS n FROM performance_schema.data_lock_waits w \
         JOIN performance_schema.threads b ON b.THREAD_ID = w.BLOCKING_THREAD_ID \
         WHERE b.PROCESSLIST_ID = ?"
    };
    for _ in 0..200 {
        let rows = query(db, sql, vec![holder.into()]).await;
        if common::get_int(&rows[0], "n").unwrap_or_default() > 0 {
            return;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let sessions = if common::is_postgres(db) {
        "SELECT CAST(pid AS BIGINT) AS id, COALESCE(wait_event_type, '') AS state, query AS info \
         FROM pg_stat_activity WHERE query LIKE '%infra_file%'"
    } else {
        "SELECT CAST(ID AS SIGNED) AS id, COALESCE(STATE, '') AS state, COALESCE(INFO, '') AS info \
         FROM information_schema.PROCESSLIST WHERE COMMAND <> 'Sleep'"
    };
    let sessions: Vec<(i64, String, String)> = query(db, sessions, vec![])
        .await
        .iter()
        .map(|row| {
            (
                common::get_int(row, "id").unwrap_or_default(),
                row.try_get::<String>("", "state").unwrap_or_default(),
                row.try_get::<String>("", "info").unwrap_or_default(),
            )
        })
        .collect();
    panic!("乙的登记没有在 10 秒内等到闸门锁（持锁连接 {holder}）：{sessions:?}");
}

async fn cleanup(db: &DatabaseConnection) {
    drop_trigger(db).await;
    db.execute_unprepared(&format!("DROP TABLE IF EXISTS {GATE_TABLE}"))
        .await
        .unwrap();
    execute(
        db,
        &format!(
            "DELETE FROM infra_file WHERE config_id IN (SELECT id FROM infra_file_config WHERE name LIKE '{TAG}%')"
        ),
        vec![],
    )
    .await;
    execute(
        db,
        &format!("DELETE FROM infra_file_config WHERE name LIKE '{TAG}%'"),
        vec![],
    )
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 或 PostgreSQL 与 Redis"]
async fn failed_registration_keeps_object_of_concurrent_upload() {
    let app = TestApp::new().await;
    let db = &app.db;
    let admin = login(&app).await;
    let original_master: Option<i64> = query(
        db,
        &format!(
            "SELECT id FROM infra_file_config WHERE master = TRUE AND deleted = 0 AND name NOT LIKE '{TAG}%'"
        ),
        vec![],
    )
    .await
    .first()
    .map(|row| row.try_get::<i64>("", "id").unwrap());
    cleanup(db).await;
    db.execute_unprepared(&format!("CREATE TABLE {GATE_TABLE} (id INT PRIMARY KEY)"))
        .await
        .unwrap();
    execute(
        db,
        &format!("INSERT INTO {GATE_TABLE} (id) VALUES (1)"),
        vec![],
    )
    .await;
    let base = std::env::temp_dir().join(format!("yudao-rs-fcomp-{}", std::process::id()));
    std::fs::create_dir_all(&base).unwrap();
    let base = base.canonicalize().unwrap();
    let body = app
        .send(
            Method::POST,
            "/admin-api/infra/file-config/create",
            &admin.headers(),
            Some(&json!({
                "name": format!("{TAG} local"), "storage": 10,
                "config": {"basePath": base.to_str().unwrap(), "domain": DOMAIN},
            })),
        )
        .await;
    let config = ok(&body);
    let config = config
        .as_i64()
        .or_else(|| config.as_str().and_then(|id| id.parse().ok()))
        .unwrap();
    ok(&app
        .send(
            Method::PUT,
            &format!("/admin-api/infra/file-config/update-master?id={config}"),
            &admin.headers(),
            Some(&json!({})),
        )
        .await);
    create_trigger(db, config).await;
    let date = yudao_framework::common::util::time::now()
        .format("%Y%m%d")
        .to_string();
    let object = |name: &str| base.join(format!("{date}/{name}"));
    let path = |name: &str| format!("{date}/{name}");
    let (fail, slow) = (content(FAIL_LEN), content(SLOW_LEN));

    // 1. 只有甲且登记失败，保留对象但没有对应的记录
    let failed = upload(&app, &admin, SEQUENTIAL_NAME, &fail).await;
    assert_eq!(failed["code"], 500, "{failed}");
    assert_eq!(std::fs::read(object(SEQUENTIAL_NAME)).unwrap(), fail);
    assert_eq!(alive_count(db, config, &path(SEQUENTIAL_NAME)).await, 0);

    // 2. 乙写完存储、正在登记时，甲写同一对象并登记失败：保留对象，乙登记成功后可读
    let (_gate_db, gate, holder) = hold_gate().await;
    let slow_task = {
        let (app, admin, slow) = (app.clone(), admin.clone(), slow.clone());
        tokio::spawn(async move { upload(&app, &admin, RACE_NAME, &slow).await })
    };
    wait_insert_blocked(db, holder).await;
    assert_eq!(
        std::fs::read(object(RACE_NAME)).unwrap(),
        slow,
        "乙已写入存储"
    );
    let failed = upload(&app, &admin, RACE_NAME, &fail).await;
    assert_eq!(failed["code"], 500, "{failed}");
    assert_eq!(
        std::fs::read(object(RACE_NAME)).ok().as_deref(),
        Some(fail.as_slice()),
        "甲删掉了乙正在登记的对象（同名覆盖后对象是甲写入的内容）"
    );
    gate.commit().await.unwrap();
    let uploaded = slow_task.await.unwrap();
    let url = ok(&uploaded).as_str().unwrap().to_owned();
    assert_eq!(alive_count(db, config, &path(RACE_NAME)).await, 1);
    assert_eq!(
        download(&app, &url).await.as_deref(),
        Some(fail.as_slice()),
        "乙登记成功的文件应可读"
    );
    // 路径里的 `%` 转义不完整：同 Tomcat，HTTP 400、空响应体
    let broken = format!("/admin-api/infra/file/{config}/get/a%zz.png");
    let (status, _, bytes) = app
        .raw(Request::get(broken).body(Body::empty()).unwrap())
        .await;
    assert_eq!(
        (status, bytes.is_empty()),
        (StatusCode::BAD_REQUEST, true),
        "{bytes:?}"
    );

    // 3. 两方都登记失败，保留最后一次写入的内容
    let (_gate_db, gate, holder) = hold_gate().await;
    let slow_task = {
        let (app, admin, slow) = (app.clone(), admin.clone(), slow.clone());
        tokio::spawn(async move { upload(&app, &admin, BOTH_FAIL_NAME, &slow).await })
    };
    wait_insert_blocked(db, holder).await;
    let failed = upload(&app, &admin, BOTH_FAIL_NAME, &fail).await;
    assert_eq!(failed["code"], 500, "{failed}");
    assert!(object(BOTH_FAIL_NAME).exists(), "乙仍在登记，应保留对象");
    gate.commit().await.unwrap();
    let failed = slow_task.await.unwrap();
    assert_eq!(failed["code"], 500, "{failed}");
    assert_eq!(std::fs::read(object(BOTH_FAIL_NAME)).unwrap(), fail);
    assert_eq!(alive_count(db, config, &path(BOTH_FAIL_NAME)).await, 0);

    // 4. 批量删除按编号升序逐个处理，与请求里的先后无关：不合法的路径排第几个，就只删掉它之前的内容，
    // 记录全部保留
    for bad in 0..3 {
        let last_id = query(
            db,
            "SELECT COALESCE(MAX(id), 0) AS n FROM infra_file",
            vec![],
        )
        .await;
        let last_id = common::get_int(&last_id[0], "n").unwrap();
        let ids = [last_id + 1, last_id + 2, last_id + 3];
        std::fs::create_dir_all(base.join(format!("batch-{bad}"))).unwrap();
        let object = |index: usize| base.join(format!("batch-{bad}/{index}.txt"));
        for (index, id) in ids.into_iter().enumerate() {
            let path = if index == bad {
                "../bad.txt".to_owned()
            } else {
                std::fs::write(object(index), b"x").unwrap();
                format!("batch-{bad}/{index}.txt")
            };
            execute(
                db,
                "INSERT INTO infra_file (id, config_id, name, path, url, type, size) \
                 VALUES (?, ?, 'a.txt', ?, 'http://cdn.example/a.txt', 'text/plain', 1)",
                vec![id.into(), config.into(), path.into()],
            )
            .await;
        }
        let uri = format!(
            "/admin-api/infra/file/delete-list?ids={},{},{}",
            ids[2], ids[0], ids[1]
        );
        let body = app.send(Method::DELETE, &uri, &admin.headers(), None).await;
        assert_eq!(body["code"], 1_001_003_003, "{body}");
        for index in (0..3).filter(|index| *index != bad) {
            assert_eq!(
                object(index).exists(),
                index > bad,
                "第 {bad} 个不合法：{index}"
            );
        }
        let alive = query(
            db,
            "SELECT COUNT(*) AS n FROM infra_file WHERE id IN (?, ?, ?) AND deleted = 0",
            ids.map(Into::into).to_vec(),
        )
        .await;
        assert_eq!(common::get_int(&alive[0], "n"), Some(3));
    }

    if let Some(id) = original_master {
        ok(&app
            .send(
                Method::PUT,
                &format!("/admin-api/infra/file-config/update-master?id={id}"),
                &admin.headers(),
                Some(&json!({})),
            )
            .await);
    }
    cleanup(db).await;
    std::fs::remove_dir_all(&base).unwrap();
}
