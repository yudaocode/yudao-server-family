//! Excel 导出与用户导入的真实 MySQL + Redis 集成测试：响应头、sheet 名、表头、单元格类型、字典
//! label、导出不分页、无权限 403、访问日志操作类型为导出（5）；用户导入的新增、更新、逐行失败原因、
//! 失败键覆盖保持位置、禁用后令牌失效、`updateSupport` 取查询串或表单、空文件与缺少文件。

mod common;

use std::io::Cursor;

use axum::body::Body;
use axum::http::{Method, Request, StatusCode, header};
use calamine::{Data, Reader};
use common::{Fixture, TestApp, execute, query};
use serde_json::{Value as Json, json};
use yudao_framework::excel::{Cell, ExcelSheet};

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
    Session {
        tenant,
        auth: format!("Bearer {}", body["data"]["accessToken"].as_str().unwrap()),
    }
}

/// 导出的工作簿：唯一 sheet 的名称与全部行。
struct Workbook {
    sheet: String,
    rows: Vec<Vec<Data>>,
}

impl Workbook {
    fn header(&self) -> Vec<String> {
        self.rows[0].iter().map(ToString::to_string).collect()
    }

    /// 第 `column` 列等于 `value` 的数据行。
    fn find(&self, column: usize, value: &str) -> &Vec<Data> {
        self.rows[1..]
            .iter()
            .find(|row| row[column] == Data::String(value.to_owned()))
            .unwrap_or_else(|| panic!("没有找到 {value}"))
    }
}

/// GET 导出接口：断言 200、Excel 响应头与文件名，返回解析后的工作簿。
async fn export(app: &TestApp, session: &Session, uri: &str, filename: &str) -> Workbook {
    let request = common::build(Method::GET, uri, &session.headers(), None);
    let (status, headers, bytes) = app.raw(request).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{uri}: {}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(
        headers[header::CONTENT_TYPE],
        "application/vnd.ms-excel;charset=UTF-8"
    );
    assert_eq!(
        headers[header::CONTENT_DISPOSITION].to_str().unwrap(),
        format!("attachment;filename={}", common::encode(filename))
    );
    let mut workbook = calamine::open_workbook_auto_from_rs(Cursor::new(bytes)).unwrap();
    let names = workbook.sheet_names();
    assert_eq!(names.len(), 1);
    let sheet = names[0].clone();
    let range = workbook.worksheet_range(&sheet).unwrap();
    Workbook {
        sheet,
        rows: range.rows().map(<[Data]>::to_vec).collect(),
    }
}

async fn dict_label(app: &TestApp, dict_type: &str, value: &str) -> String {
    query(
        &app.db,
        "SELECT label FROM system_dict_data WHERE dict_type = ? AND value = ? AND deleted = 0",
        vec![dict_type.into(), value.into()],
    )
    .await[0]
        .try_get("", "label")
        .unwrap()
}

fn text(value: &str) -> Data {
    Data::String(value.to_owned())
}

fn is_date(cell: &Data) -> bool {
    matches!(cell, Data::DateTime(_))
}

/// 用户导入文件：表头 + 每行 7 列文本（空串写空单元格）。
fn import_file(rows: &[[&str; 7]]) -> Vec<u8> {
    let mut sheet = ExcelSheet::new(
        "用户列表",
        &[
            "登录名称",
            "用户名称",
            "部门编号",
            "用户邮箱",
            "手机号码",
            "用户性别",
            "账号状态",
        ],
    );
    for row in rows {
        sheet.push(
            row.iter()
                .map(|value| {
                    if value.is_empty() {
                        Cell::Empty
                    } else {
                        Cell::Text((*value).to_owned())
                    }
                })
                .collect(),
        );
    }
    sheet.to_xlsx().unwrap()
}

/// multipart 上传：`file` 文件部件加若干表单字段。
fn multipart(
    uri: &str,
    session: &Session,
    file: Option<&[u8]>,
    fields: &[(&str, &str)],
) -> Request<Body> {
    let boundary = "rust-it-excel-boundary";
    let mut body = Vec::new();
    for (name, value) in fields {
        body.extend_from_slice(
            format!(
                "--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n"
            )
            .as_bytes(),
        );
    }
    if let Some(file) = file {
        body.extend_from_slice(
            format!(
                "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"users.xlsx\"\r\n\
                 Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n"
            )
            .as_bytes(),
        );
        body.extend_from_slice(file);
        body.extend_from_slice(b"\r\n");
    }
    body.extend_from_slice(format!("--{boundary}--\r\n").as_bytes());
    let mut request = Request::builder().method(Method::POST).uri(uri).header(
        header::CONTENT_TYPE,
        format!("multipart/form-data; boundary={boundary}"),
    );
    for (name, value) in session.headers() {
        request = request.header(name, value);
    }
    request.body(Body::from(body)).unwrap()
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn exports_and_user_import_round_trip() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("excel");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin_id = fixture
        .user(&app.db, tenant, "rustexadm", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, admin_id, role).await;
    let plain_id = fixture
        .user(&app.db, tenant, "rustimpb", "pass1234", 0)
        .await;
    let admin = login(&app, tenant, "rustexadm", "pass1234").await;
    let plain = login(&app, tenant, "rustimpb", "pass1234").await;

    // 1. 用户导出：pageSize=1 也导出全部；编号是文本，状态写字典 label，登录时间是日期单元格
    let users = export(
        &app,
        &admin,
        "/admin-api/system/user/export-excel?pageNo=1&pageSize=1",
        "用户数据.xls",
    )
    .await;
    assert_eq!(users.sheet, "数据");
    assert_eq!(
        users.header(),
        [
            "用户编号",
            "用户名称",
            "用户昵称",
            "部门名称",
            "用户邮箱",
            "手机号码",
            "用户性别",
            "帐号状态",
            "最后登录IP",
            "最后登录时间"
        ]
    );
    assert_eq!(users.rows.len(), 3, "两个用户都导出");
    let row = users.find(1, "rustexadm");
    assert_eq!(row[0], text(&admin_id.to_string()));
    assert_eq!(row[7], text(&dict_label(&app, "common_status", "0").await));
    assert!(is_date(&row[9]), "{:?}", row[9]);
    // 超出 tinyint 范围的状态按原值比较，没有匹配（不截断成其它状态）
    let none = export(
        &app,
        &admin,
        "/admin-api/system/user/export-excel?pageNo=1&pageSize=10&status=65536",
        "用户数据.xls",
    )
    .await;
    assert_eq!(none.rows.len(), 1, "只有表头");
    // 无权限：JSON 403
    let body = app
        .get(
            "/admin-api/system/user/export-excel?pageNo=1&pageSize=10",
            &plain.headers(),
        )
        .await;
    assert_eq!(body["code"], 403, "{body}");
    // 分页参数仍按 1..200 校验
    let body = app
        .get(
            "/admin-api/system/user/export-excel?pageNo=1&pageSize=201",
            &admin.headers(),
        )
        .await;
    assert_eq!(body["code"], 400, "{body}");

    // 2. 导入模板：只需登录；部门编号是文本，性别、状态写 label
    let template = export(
        &app,
        &plain,
        "/admin-api/system/user/get-import-template",
        "用户导入模板.xls",
    )
    .await;
    assert_eq!(template.sheet, "用户列表");
    assert_eq!(template.rows.len(), 3);
    assert_eq!(
        template.rows[1],
        vec![
            text("yunai"),
            text("芋道"),
            text("1"),
            text("yunai@iocoder.cn"),
            text("15601691300"),
            text(&dict_label(&app, "system_user_sex", "1").await),
            text(&dict_label(&app, "common_status", "0").await),
        ]
    );

    // 3. 导入（updateSupport 走查询串）
    let male = dict_label(&app, "system_user_sex", "1").await;
    let enable = dict_label(&app, "common_status", "0").await;
    let disable = dict_label(&app, "common_status", "1").await;
    let file = import_file(&[
        [
            "rustimpa",
            "导入A",
            "",
            "rustimpa@example.com",
            "15601690001",
            &male,
            &enable,
        ],
        ["", "无名", "", "", "", "", ""],
        ["bad!", "x", "", "", "", "", ""],
        ["rustexadm", "改名", "", "", "", "", &disable],
        ["rustimpb", "新昵称B", "", "", "", "", &disable],
        ["bad!", "x", "", "bad", "", "", ""],
    ]);
    let (status, _, raw) = app
        .raw(multipart(
            "/admin-api/system/user/import?updateSupport=true",
            &admin,
            Some(&file),
            &[],
        ))
        .await;
    assert_eq!(status, StatusCode::OK);
    let raw = String::from_utf8(raw).unwrap();
    let body: Json = serde_json::from_str(&raw).unwrap();
    assert_eq!(body["code"], 0, "{body}");
    // serde_json::Value 的对象按键排序，顺序从原始响应体检查
    let positions: Vec<usize> = ["\"第 2 行\":", "\"bad!\":", "\"rustexadm\":"]
        .iter()
        .map(|key| raw.find(key).unwrap_or_else(|| panic!("{raw}")))
        .collect();
    assert!(
        positions.windows(2).all(|pair| pair[0] < pair[1]),
        "失败键按首次出现排序: {raw}"
    );
    assert_eq!(body["data"]["createUsernames"], json!(["rustimpa"]));
    assert_eq!(body["data"]["updateUsernames"], json!(["rustimpb"]));
    let failures = body["data"]["failureUsernames"].as_object().unwrap();
    assert_eq!(failures.len(), 3, "{body}");
    assert_eq!(failures["第 2 行"], "username: 用户账号不能为空");
    assert_eq!(
        failures["bad!"], "username: 用户账号由 数字、字母 组成, email: 邮箱格式不正确",
        "同名再次失败覆盖原因"
    );
    assert_eq!(failures["rustexadm"], "超级管理员或租户管理员账号不能禁用");
    // 新用户：初始密码可登录，状态、性别取自 Excel，岗位为空数组
    let created = query(
        &app.db,
        "SELECT nickname, status, sex, post_ids, mobile FROM system_users WHERE tenant_id = ? AND username = 'rustimpa' AND deleted = 0",
        vec![tenant.into()],
    )
    .await;
    assert_eq!(created.len(), 1);
    let nickname: String = created[0].try_get("", "nickname").unwrap();
    let post_ids: String = created[0].try_get("", "post_ids").unwrap();
    let sex = i32::try_from(common::get_int(&created[0], "sex").unwrap()).unwrap();
    assert_eq!(
        (nickname.as_str(), post_ids.as_str(), sex),
        ("导入A", "[]", 1)
    );
    login(&app, tenant, "rustimpa", "123456").await;
    // 更新：只改非空字段；禁用后原令牌失效
    let updated = query(
        &app.db,
        "SELECT nickname, status FROM system_users WHERE id = ?",
        vec![plain_id.into()],
    )
    .await;
    let nickname: String = updated[0].try_get("", "nickname").unwrap();
    let status = common::get_int(&updated[0], "status").unwrap();
    assert_eq!((nickname.as_str(), status), ("新昵称B", 1));
    let body = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &plain.headers(),
        )
        .await;
    assert_eq!(body["code"], 401, "{body}");
    // 管理员没有被改
    let kept = query(
        &app.db,
        "SELECT nickname, status FROM system_users WHERE id = ?",
        vec![admin_id.into()],
    )
    .await;
    let status = common::get_int(&kept[0], "status").unwrap();
    assert_eq!(status, 0);

    // 4. 不支持更新（表单字段 false）：已存在的账号失败
    let file = import_file(&[["rustimpa", "再导", "", "", "", "", ""]]);
    let body = app
        .call(multipart(
            "/admin-api/system/user/import",
            &admin,
            Some(&file),
            &[("updateSupport", "false")],
        ))
        .await;
    assert_eq!(body["code"], 0, "{body}");
    assert_eq!(
        body["data"]["failureUsernames"]["rustimpa"],
        "用户账号已经存在"
    );
    // 只有表头：导入数据为空；无权限：403
    let body = app
        .call(multipart(
            "/admin-api/system/user/import",
            &admin,
            Some(&import_file(&[])),
            &[],
        ))
        .await;
    assert_eq!(body["code"], 1_002_003_004, "{body}");
    let other = login(&app, tenant, "rustimpa", "123456").await;
    let body = app
        .call(multipart(
            "/admin-api/system/user/import",
            &other,
            Some(&file),
            &[],
        ))
        .await;
    assert_eq!(body["code"], 403, "{body}");

    // 5. infra 导出
    let configs = export(
        &app,
        &admin,
        "/admin-api/infra/config/export-excel?pageNo=1&pageSize=1000&key=system.user.init-password",
        "参数配置.xls",
    )
    .await;
    assert_eq!(configs.sheet, "数据");
    assert_eq!(
        configs.header(),
        [
            "参数配置序号",
            "参数分类",
            "参数名称",
            "参数键名",
            "参数键值",
            "参数类型",
            "是否可见",
            "备注",
            "创建时间"
        ]
    );
    let config = query(
        &app.db,
        "SELECT type, CASE WHEN visible THEN 'true' ELSE 'false' END AS visible FROM infra_config WHERE config_key = 'system.user.init-password'",
        vec![],
    )
    .await;
    let kind = common::get_int(&config[0], "type").unwrap().to_string();
    let visible: String = config[0].try_get("", "visible").unwrap();
    let row = configs.find(3, "system.user.init-password");
    assert_eq!(
        row[5],
        text(&dict_label(&app, "infra_config_type", &kind).await)
    );
    assert_eq!(
        row[6],
        text(&dict_label(&app, "infra_boolean_string", &visible).await)
    );
    assert!(is_date(&row[8]));

    let jobs = export(
        &app,
        &admin,
        "/admin-api/infra/job/export-excel?pageNo=1&pageSize=10",
        "定时任务.xls",
    )
    .await;
    assert_eq!(
        jobs.header(),
        [
            "任务编号",
            "任务名称",
            "任务状态",
            "处理器的名字",
            "处理器的参数",
            "CRON 表达式",
            "监控超时时间",
            "创建时间"
        ]
    );
    let job_count = query(
        &app.db,
        "SELECT COUNT(*) AS n FROM infra_job WHERE deleted = 0",
        vec![],
    )
    .await[0]
        .try_get::<i64>("", "n")
        .unwrap();
    assert_eq!(jobs.rows.len() as i64, job_count + 1);
    if let Some(row) = jobs.rows.get(1) {
        assert!(matches!(row[0], Data::String(_)), "任务编号是文本");
        assert!(matches!(row[6], Data::Float(_)), "监控超时时间是数值");
    }

    let job_logs = export(
        &app,
        &admin,
        "/admin-api/infra/job-log/export-excel?pageNo=1&pageSize=10&beginTime=2099-01-01%2000:00:00",
        "任务日志.xls",
    )
    .await;
    assert_eq!(job_logs.header().len(), 11);
    assert_eq!(job_logs.rows.len(), 1, "单值 beginTime 过滤");

    // 错误日志：处理用户编号是数值单元格
    execute(
        &app.db,
        "INSERT INTO infra_api_error_log (trace_id, user_id, user_type, application_name, request_method, request_url, \
         request_params, user_ip, user_agent, exception_time, exception_name, exception_message, \
         exception_root_cause_message, exception_stack_trace, exception_class_name, exception_file_name, \
         exception_method_name, exception_line_number, process_status, process_time, process_user_id, tenant_id) \
         VALUES ('', 0, 2, 'rust-it-excel', 'GET', '/admin-api/rust-it-excel', '{}', '127.0.0.1', 'it', NOW(), \
         'E', 'm', 'r', 's', '', '', '', 0, 1, NOW(), 7, ?)",
        vec![tenant.into()],
    )
    .await;
    let errors = export(
        &app,
        &admin,
        "/admin-api/infra/api-error-log/export-excel?pageNo=1&pageSize=10&applicationName=rust-it-excel",
        "API 错误日志.xls",
    )
    .await;
    assert_eq!(errors.header().len(), 23);
    assert_eq!(errors.rows.len(), 2);
    let row = &errors.rows[1];
    assert_eq!(row[3], text(&dict_label(&app, "user_type", "2").await));
    assert_eq!(
        row[19],
        text(&dict_label(&app, "infra_api_error_log_process_status", "1").await)
    );
    assert_eq!(row[21], Data::Float(7.0));

    // 访问日志异步写入：导出请求的操作类型为 5
    tokio::time::sleep(std::time::Duration::from_millis(800)).await;
    let accesses = export(
        &app,
        &admin,
        "/admin-api/infra/api-access-log/export-excel?pageNo=1&pageSize=10&requestUrl=export-excel",
        "API 访问日志.xls",
    )
    .await;
    assert_eq!(accesses.header().len(), 19);
    let operate = dict_label(&app, "infra_operate_type", "5").await;
    let exported: Vec<&Vec<Data>> = accesses.rows[1..]
        .iter()
        .filter(|row| row[6] == text("/admin-api/system/user/export-excel"))
        .collect();
    assert!(!exported.is_empty());
    assert!(exported.iter().all(|row| row[13] == text(&operate)));
    let types: Vec<Json> = query(
        &app.db,
        "SELECT operate_type FROM infra_api_access_log WHERE tenant_id = ? AND request_url LIKE '%export-excel' ",
        vec![tenant.into()],
    )
    .await
    .iter()
    .map(|row| json!(i32::try_from(common::get_int(row, "operate_type").unwrap()).unwrap()))
    .collect();
    assert!(types.iter().all(|value| *value == json!(5)), "{types:?}");

    fixture.cleanup(&app.db).await;
}

/// 用户导入缺少文件部件：系统异常，先于 `updateSupport` 的转换与权限校验；匿名请求仍先被鉴权拒绝。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn import_without_file_part() {
    const URI: &str = "/admin-api/system/user/import";
    let app = TestApp::new().await;
    let fixture = Fixture::new("excpart");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin_id = fixture
        .user(&app.db, tenant, "rustexpadm", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, admin_id, role).await;
    fixture
        .user(&app.db, tenant, "rustexppla", "pass1234", 0)
        .await;
    let admin = login(&app, tenant, "rustexpadm", "pass1234").await;
    let plain = login(&app, tenant, "rustexppla", "pass1234").await;
    let anonymous = Session {
        tenant: tenant.to_string(),
        auth: String::new(),
    };
    let other = [("other", "x")];
    let mut renamed = Request::builder().method(Method::POST).uri(URI).header(
        header::CONTENT_TYPE,
        "multipart/form-data; boundary=rust-it-part",
    );
    for (name, value) in admin.headers() {
        renamed = renamed.header(name, value);
    }
    let renamed = renamed
        .body(Body::from(
            "--rust-it-part\r\nContent-Disposition: form-data; name=\"files\"; filename=\"a.xlsx\"\r\n\r\nx\r\n\
             --rust-it-part--\r\n",
        ))
        .unwrap();
    let mut differences = Vec::new();
    for (name, request, expected) in [
        ("只有文本部件", multipart(URI, &admin, None, &other), 500),
        (
            "file 没有文件名",
            multipart(URI, &admin, None, &[("file", "x")]),
            500,
        ),
        ("文件部件叫别的名字", renamed, 500),
        (
            "JSON 请求体",
            common::build(Method::POST, URI, &admin.headers(), Some(&json!({}))),
            500,
        ),
        (
            "缺文件且 updateSupport 不合法",
            multipart(
                "/admin-api/system/user/import?updateSupport=bad",
                &admin,
                None,
                &other,
            ),
            500,
        ),
        (
            "没有权限且缺文件",
            multipart(URI, &plain, None, &other),
            500,
        ),
        (
            "没有权限且有文件",
            multipart(URI, &plain, Some(&import_file(&[])), &[]),
            403,
        ),
        (
            "匿名且缺文件",
            multipart(URI, &anonymous, None, &other),
            401,
        ),
    ] {
        let body = app.call(request).await;
        if body["code"] != expected {
            differences.push(format!("{name}：{body}，应为 {expected}"));
        }
    }
    fixture.cleanup(&app.db).await;
    assert!(
        differences.is_empty(),
        "与 Java 不同，共 {} 处：\n{}",
        differences.len(),
        differences.join("\n")
    );
}

/// multipart 损坏时两个上传入口都按系统异常返回，超过上限报 400；正文里没有边界时算缺少文件，上传接口报 400。期望值取自固定 Java
/// 9be291b8 的真实控制器与内嵌 Tomcat 对同样请求的返回。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn broken_or_oversized_multipart() {
    const BROKEN: &str = "系统异常";
    const TOO_LARGE: &str = "上传文件过大，请调整后重试";
    const MISSING: &str = "请求参数不正确:文件附件不能为空";
    let app = TestApp::new().await;
    let fixture = Fixture::new("excmp");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustexmp", "pass1234", 0)
        .await;
    // 没有导入权限：解析失败同样先于权限校验
    let session = login(&app, tenant, "rustexmp", "pass1234").await;
    let file =
        "--x\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n\r\nabc";
    let form = "multipart/form-data; boundary=x";
    let mut differences = Vec::new();
    for (name, content_type, body, import, upload) in [
        ("文件没有结束边界", form, file.to_owned(), BROKEN, BROKEN),
        ("部件头被截断", form, file[..40].to_owned(), BROKEN, BROKEN),
        (
            "filename 没有等号",
            form,
            file.replace("=\"a.txt\"", "") + "\r\n--x--\r\n",
            BROKEN,
            BROKEN,
        ),
        (
            "缺少 boundary",
            "multipart/form-data",
            format!("{file}\r\n--x--\r\n"),
            BROKEN,
            BROKEN,
        ),
        (
            "multipart/mixed 截断",
            "multipart/mixed; boundary=x",
            file.to_owned(),
            BROKEN,
            BROKEN,
        ),
        (
            "file 是文本字段",
            form,
            file.replace("; filename=\"a.txt\"", "") + "\r\n--x--\r\n",
            BROKEN,
            "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file'; Cannot convert value of type 'java.lang.String' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file': no matching editors or conversion strategy found",
        ),
        ("空请求体", form, String::new(), BROKEN, MISSING),
        ("正文里没有边界", form, "hello".to_owned(), BROKEN, MISSING),
        (
            "51 个部件",
            form,
            "--x\r\nContent-Disposition: form-data; name=\"t\"\r\n\r\n1\r\n".repeat(50)
                + file
                + "\r\n--x--\r\n",
            TOO_LARGE,
            TOO_LARGE,
        ),
        (
            "部件头超过 512 字节",
            form,
            file.replace("a.txt", &"a".repeat(512)) + "\r\n--x--\r\n",
            TOO_LARGE,
            TOO_LARGE,
        ),
        (
            "文件超过 16 MiB",
            form,
            file.to_owned() + &"a".repeat(16 * 1024 * 1024) + "\r\n--x--\r\n",
            TOO_LARGE,
            TOO_LARGE,
        ),
    ] {
        for (uri, expected) in [
            ("/admin-api/system/user/import", import),
            ("/admin-api/infra/file/upload", upload),
        ] {
            let mut request = Request::post(uri).header(header::CONTENT_TYPE, content_type);
            for (name, value) in session.headers() {
                request = request.header(name, value);
            }
            let body = app
                .call(request.body(Body::from(body.clone())).unwrap())
                .await;
            if body["msg"] != expected {
                differences.push(format!("{uri} {name}：{body}，应为 {expected}"));
            }
        }
    }
    fixture.cleanup(&app.db).await;
    assert!(
        differences.is_empty(),
        "与 Java 不同：\n{}",
        differences.join("\n")
    );
}
