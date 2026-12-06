//! 验证码 `/admin-api/system/captcha/{get,check}` 与登录二次校验，连接真实 Redis（和 MySQL）。
//!
//! 断言来源：AJ-Captcha 2.0.0 `BlockPuzzleCaptchaServiceImpl`、`ClickWordCaptchaServiceImpl`、
//! yudao `PictureWordCaptchaServiceImpl`；前端 `yudao-ui-admin-vue3` 的 `Verifition` 组件（AES-ECB-PKCS7）。
//! 设置 `YUDAO_TEST_CAPTCHA_OUTPUT=<目录>` 时把生成的图片写到该目录，供人工查看。

mod common;

use aes::Aes128;
use aes::cipher::generic_array::GenericArray;
use aes::cipher::{BlockEncrypt, KeyInit};
use base64::Engine;
use base64::engine::general_purpose::STANDARD;
use redis::AsyncCommands;
use serde_json::{Value as Json, json};
use yudao_module_system::{CaptchaMode, CaptchaType};

use common::{Fixture, TestApp};

/// 前端 `aesEncrypt`：CryptoJS AES-ECB-Pkcs7，输出 Base64。
fn aes_encrypt(plain: &str, key: &str) -> String {
    let cipher = Aes128::new_from_slice(key.as_bytes()).unwrap();
    let mut data = plain.as_bytes().to_vec();
    let pad = 16 - data.len() % 16;
    data.extend(std::iter::repeat_n(pad as u8, pad));
    for chunk in data.chunks_mut(16) {
        cipher.encrypt_block(GenericArray::from_mut_slice(chunk));
    }
    STANDARD.encode(data)
}

fn save_image(name: &str, base64: &str) {
    if let Ok(dir) = std::env::var("YUDAO_TEST_CAPTCHA_OUTPUT") {
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(format!("{dir}/{name}"), STANDARD.decode(base64).unwrap()).unwrap();
    }
}

async fn get(app: &TestApp, captcha_type: &str) -> Json {
    app.post_json(
        "/admin-api/system/captcha/get",
        &[],
        &json!({"captchaType": captcha_type}),
    )
    .await
}

async fn check(app: &TestApp, captcha_type: &str, token: &str, point_json: &str) -> Json {
    app.post_json(
        "/admin-api/system/captcha/check",
        &[],
        &json!({"captchaType": captcha_type, "pointJson": point_json, "token": token}),
    )
    .await
}

async fn stored(app: &TestApp, token: &str) -> String {
    let mut redis = app.redis.clone();
    let value: Option<String> = redis.get(format!("RUNNING:CAPTCHA:{token}")).await.unwrap();
    value.expect("一次 key 应存在")
}

fn data(body: &Json) -> (&str, &str) {
    assert_eq!(body["repCode"], "0000", "{body}");
    assert_eq!(body["success"], true);
    (
        body["repData"]["token"].as_str().unwrap(),
        body["repData"]["secretKey"].as_str().unwrap(),
    )
}

/// 基线 `aj.captcha.type: blockPuzzle`：忽略请求的类型；滑块通过后可用于一次登录。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn block_puzzle_round_trip_and_login() {
    let app = TestApp::new().await.with_captcha();
    let body = get(&app, "clickWord").await;
    let (token, key) = data(&body);
    assert_eq!(token.len(), 32);
    assert_eq!(key.len(), 16);
    assert!(
        body["repData"]["jigsawImageBase64"].is_string(),
        "单一类型模式忽略 captchaType"
    );
    assert!(body["repData"]["wordList"].is_null());
    assert!(body["repMsg"].is_null());
    let original = body["repData"]["originalImageBase64"].as_str().unwrap();
    save_image("block-original.jpg", original);
    save_image(
        "block-jigsaw.png",
        body["repData"]["jigsawImageBase64"].as_str().unwrap(),
    );
    assert!(
        STANDARD
            .decode(original)
            .unwrap()
            .starts_with(&[0xFF, 0xD8]),
        "底图为 JPG"
    );

    let point: Json = serde_json::from_str(&stored(&app, token).await).unwrap();
    let x = point["x"].as_i64().unwrap();
    assert!((200..=262).contains(&x));
    assert_eq!(point["y"], 5);
    assert_eq!(point["secretKey"], key);

    // 偏差 5.75 截断为 5，仍在容差内（前端按缩放比例算出带小数的 x）
    let plain = format!(r#"{{"x":{}.75,"y":5}}"#, x + 5);
    let response = check(&app, "blockPuzzle", token, &aes_encrypt(&plain, key)).await;
    assert_eq!(response["repCode"], "0000", "{response}");
    assert_eq!(response["repData"]["result"], true);
    assert_eq!(response["repData"]["token"], token);
    // 一次 key 已消费
    let response = check(&app, "blockPuzzle", token, &aes_encrypt(&plain, key)).await;
    assert_eq!(
        response,
        json!({"repCode": "6110", "repMsg": "验证码已失效，请重新获取", "repData": null, "success": false})
    );

    let verification = aes_encrypt(&format!("{token}---{plain}"), key);
    let fixture = Fixture::new("captcha-login");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustitcaptcha", "pass1234", 0)
        .await;
    let header = tenant.to_string();
    let login = json!({"username": "rustitcaptcha", "password": "pass1234", "captchaVerification": verification});
    let response = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &header)],
            &login,
        )
        .await;
    assert_eq!(response["code"], 0, "{response}");
    let response = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &header)],
            &login,
        )
        .await;
    assert_eq!(response["code"], 1_002_000_004);
    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn block_puzzle_rejects_wrong_point() {
    let app = TestApp::new().await;
    let body = get(&app, "blockPuzzle").await;
    let (token, key) = data(&body);
    let point: Json = serde_json::from_str(&stored(&app, token).await).unwrap();
    let x = point["x"].as_i64().unwrap();
    let response = check(
        &app,
        "blockPuzzle",
        token,
        &aes_encrypt(&format!(r#"{{"x":{},"y":5}}"#, x + 6), key),
    )
    .await;
    assert_eq!(
        response,
        json!({"repCode": "6111", "repMsg": "验证失败", "repData": null, "success": false})
    );

    // y 不等也失败
    let body = get(&app, "blockPuzzle").await;
    let (token, key) = data(&body);
    let point: Json = serde_json::from_str(&stored(&app, token).await).unwrap();
    let plain = format!(r#"{{"x":{},"y":6}}"#, point["x"]);
    assert_eq!(
        check(&app, "blockPuzzle", token, &aes_encrypt(&plain, key)).await["repCode"],
        "6111"
    );

    // 密文不是合法 Base64：0001，消息为异常描述
    let body = get(&app, "blockPuzzle").await;
    let (token, _) = data(&body);
    let response = check(&app, "blockPuzzle", token, "!!!").await;
    assert_eq!(response["repCode"], "0001");
    assert_eq!(response["success"], false);

    // 不存在的 token
    assert_eq!(
        check(&app, "blockPuzzle", "rust-it-none", "x").await["repCode"],
        "6110"
    );
}

/// `aj.captcha.type: default`：按请求分发三种类型。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn default_mode_dispatches_click_word_and_picture_word() {
    let mut app = TestApp::new().await;
    app.config.captcha.mode = CaptchaMode::Default;

    let response = app
        .post_json("/admin-api/system/captcha/get", &[], &json!({}))
        .await;
    assert_eq!(
        response,
        json!({"repCode": "0011", "repMsg": "类型不能为空", "repData": null, "success": false})
    );
    let response = app
        .post_json(
            "/admin-api/system/captcha/check",
            &[],
            &json!({"captchaType": "blockPuzzle"}),
        )
        .await;
    assert_eq!(response["repMsg"], "token不能为空");

    // 文字点选：按 wordList 顺序点击，±25 像素
    let body = get(&app, "clickWord").await;
    let (token, key) = data(&body);
    save_image(
        "click-word.png",
        body["repData"]["originalImageBase64"].as_str().unwrap(),
    );
    let words = body["repData"]["wordList"].as_array().unwrap();
    assert_eq!(words.len(), 3);
    let points: Json = serde_json::from_str(&stored(&app, token).await).unwrap();
    let points = points.as_array().unwrap();
    assert_eq!(points.len(), 3);
    let xs: Vec<i64> = points
        .iter()
        .map(|point| point["x"].as_i64().unwrap())
        .collect();
    assert!(
        xs.windows(2).all(|pair| pair[0] < pair[1]),
        "从左到右：{xs:?}"
    );
    let clicks: Vec<Json> = points
        .iter()
        .map(|point| json!({"x": point["x"].as_i64().unwrap() + 20, "y": point["y"].as_i64().unwrap() - 20}))
        .collect();
    let plain = serde_json::to_string(&clicks).unwrap();
    let response = check(&app, "clickWord", token, &aes_encrypt(&plain, key)).await;
    assert_eq!(response["repCode"], "0000", "{response}");
    let second: bool = {
        let mut redis = app.redis.clone();
        redis
            .exists(format!(
                "RUNNING:CAPTCHA:second-{}",
                aes_encrypt(&format!("{token}---{plain}"), key)
            ))
            .await
            .unwrap()
    };
    assert!(second, "二次 key 用前端同样的明文加密得到");

    let body = get(&app, "clickWord").await;
    let (token, key) = data(&body);
    let points: Json = serde_json::from_str(&stored(&app, token).await).unwrap();
    let mut reversed: Vec<Json> = points
        .as_array()
        .unwrap()
        .iter()
        .map(|p| json!({"x": p["x"], "y": p["y"]}))
        .collect();
    reversed.reverse();
    let response = check(
        &app,
        "clickWord",
        token,
        &aes_encrypt(&serde_json::to_string(&reversed).unwrap(), key),
    )
    .await;
    assert_eq!(response["repCode"], "6111", "顺序不对应失败");

    // 图片文字：明文输入、不区分大小写
    let body = get(&app, "pictureWord").await;
    let (token, key) = data(&body);
    save_image(
        "picture-word.png",
        body["repData"]["originalImageBase64"].as_str().unwrap(),
    );
    let value = stored(&app, token).await;
    let (text, stored_key) = value.split_once(',').unwrap();
    assert_eq!(stored_key, key);
    assert_eq!(text.len(), 4);
    assert!(
        text.chars()
            .all(|c| "ABCDEFGHJKLMNPQRSTUVWXYZ23456789".contains(c))
    );
    let response = check(&app, "pictureWord", token, &text.to_lowercase()).await;
    assert_eq!(response["repCode"], "0000", "{response}");
    let body = get(&app, "pictureWord").await;
    let (token, _) = data(&body);
    assert_eq!(
        check(&app, "pictureWord", token, "0000").await["repCode"],
        "6111"
    );

    let _ = CaptchaType::BlockPuzzle;
}

/// `aj.captcha.type: pictureWord` 单独配置：忽略请求类型；并发提交同一挑战只发一张票据；
/// 以 `second-` 开头的 token 不能触及二级票据；票据只能登录一次。
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn picture_word_single_mode_issues_one_ticket() {
    let mut app = TestApp::new().await.with_captcha();
    app.config.captcha.mode = CaptchaMode::Single(CaptchaType::PictureWord);
    let body = get(&app, "blockPuzzle").await;
    let (token, key) = data(&body);
    let (token, key) = (token.to_owned(), key.to_owned());
    assert!(
        body["repData"]["jigsawImageBase64"].is_null(),
        "单一类型模式忽略 captchaType"
    );
    let image = STANDARD
        .decode(body["repData"]["originalImageBase64"].as_str().unwrap())
        .unwrap();
    assert!(image.starts_with(&[0x89, b'P', b'N', b'G']));
    let value = stored(&app, &token).await;
    let code = value.split_once(',').unwrap().0.to_owned();

    let mut tasks = Vec::new();
    for _ in 0..8 {
        let (app, token, code) = (app.clone(), token.clone(), code.clone());
        tasks.push(tokio::spawn(async move {
            check(&app, "pictureWord", &token, &code).await["repCode"]
                .as_str()
                .unwrap()
                .to_owned()
        }));
    }
    let mut codes = Vec::new();
    for task in tasks {
        codes.push(task.await.unwrap());
    }
    assert_eq!(
        codes.iter().filter(|code| *code == "0000").count(),
        1,
        "{codes:?}"
    );
    assert!(
        codes.iter().all(|code| code == "0000" || code == "6110"),
        "{codes:?}"
    );

    let ticket = aes_encrypt(&format!("{token}---{code}"), &key);
    // 一次校验的 token 不能指向二级票据
    let response = check(&app, "pictureWord", &format!("second-{ticket}"), "x").await;
    assert_eq!(response["repCode"], "6110");
    let mut redis = app.redis.clone();
    let exists: bool = redis
        .exists(format!("RUNNING:CAPTCHA:second-{ticket}"))
        .await
        .unwrap();
    assert!(exists, "二级票据仍在");

    let fixture = Fixture::new("captcha-picture");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustitpicture", "pass1234", 0)
        .await;
    let header = tenant.to_string();
    let login =
        json!({"username": "rustitpicture", "password": "pass1234", "captchaVerification": ticket});
    let first = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &header)],
            &login,
        )
        .await;
    assert_eq!(first["code"], 0, "{first}");
    let again = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &header)],
            &login,
        )
        .await;
    assert_eq!(again["code"], 1_002_000_004, "{again}");
    // 空白票据：参数校验
    let blank =
        json!({"username": "rustitpicture", "password": "pass1234", "captchaVerification": "   "});
    let response = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &header)],
            &blank,
        )
        .await;
    assert_eq!(response["code"], 1_002_000_004, "{response}");
    fixture.cleanup(&app.db).await;
}
