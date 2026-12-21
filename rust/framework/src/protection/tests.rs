//! 路由层的行为测试：用内存存储替身验证拦截顺序、错误码与文案、Key 与「异常时删除 Key」；
//! 真实 Redis 的端到端用例标 `#[ignore]`，连接 `YUDAO_TEST_REDIS_URL` 指向的专用 Redis。

use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use axum::body::Body;
use axum::extract::Request;
use axum::routing::post;
use axum::{Extension, Router};
use serde_json::Value;
use tower::ServiceExt;

use super::*;
use crate::common::exception::{Error, ErrorCode, Result};
use crate::security::{BoxFuture, LoginUser};

/// 内存存储：限流按键计数（不做窗口滑动），幂等按键占位；可以让下一次调用失败。
#[derive(Default)]
struct Fake {
    acquired: Mutex<HashMap<String, u32>>,
    locks: Mutex<HashSet<String>>,
    deleted: Mutex<Vec<String>>,
    windows: Mutex<Vec<(u32, u32, TimeUnit)>>,
    fail: Mutex<bool>,
}

#[derive(Clone, Default)]
struct Shared(Arc<Fake>);

impl Shared {
    fn failing(&self) {
        *self.0.fail.lock().unwrap() = true;
    }

    fn check(&self) -> Result<()> {
        if *self.0.fail.lock().unwrap() {
            return Err(Error::internal("Redis 不可用"));
        }
        Ok(())
    }
}

impl ProtectionStore for Shared {
    fn try_acquire<'a>(
        &'a self,
        key: &'a str,
        count: u32,
        time: u32,
        unit: TimeUnit,
    ) -> BoxFuture<'a, Result<bool>> {
        Box::pin(async move {
            self.check()?;
            self.0.windows.lock().unwrap().push((count, time, unit));
            let mut acquired = self.0.acquired.lock().unwrap();
            let used = acquired.entry(key.to_owned()).or_default();
            if *used >= count {
                return Ok(false);
            }
            *used += 1;
            Ok(true)
        })
    }

    fn set_if_absent<'a>(
        &'a self,
        key: &'a str,
        _timeout: u32,
        _unit: TimeUnit,
    ) -> BoxFuture<'a, Result<bool>> {
        Box::pin(async move {
            self.check()?;
            Ok(self.0.locks.lock().unwrap().insert(key.to_owned()))
        })
    }

    fn delete<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<()>> {
        Box::pin(async move {
            self.check()?;
            self.0.locks.lock().unwrap().remove(key);
            self.0.deleted.lock().unwrap().push(key.to_owned());
            Ok(())
        })
    }
}

const FAILED: ErrorCode = ErrorCode::new(1_001_000_000, "业务失败");

async fn ok(Extension(calls): Extension<Arc<AtomicUsize>>) -> &'static str {
    calls.fetch_add(1, Ordering::SeqCst);
    "ok"
}

async fn echo(Extension(calls): Extension<Arc<AtomicUsize>>, body: String) -> String {
    calls.fetch_add(1, Ordering::SeqCst);
    body
}

async fn fail(Extension(calls): Extension<Arc<AtomicUsize>>) -> Result<&'static str> {
    calls.fetch_add(1, Ordering::SeqCst);
    Err(Error::service(FAILED))
}

fn build(route: axum::routing::MethodRouter, store: Option<&Shared>) -> (Router, Arc<AtomicUsize>) {
    let calls = Arc::new(AtomicUsize::new(0));
    let mut router = Router::new()
        .route("/x", route)
        .layer(Extension(Arc::clone(&calls)));
    if let Some(store) = store {
        router = router.layer(Extension(Protection::new(store.clone())));
    }
    (router, calls)
}

fn user(id: i64) -> LoginUser {
    LoginUser {
        id,
        user_type: 2,
        tenant_id: 1,
        scopes: Vec::new(),
        expires_time: chrono::NaiveDateTime::default(),
        info: Vec::new(),
        visit_tenant_id: None,
    }
}

async fn send(app: &Router, request: Request) -> (String, Option<Value>) {
    let response = app.clone().oneshot(request).await.unwrap();
    let bytes = axum::body::to_bytes(response.into_body(), 1 << 20)
        .await
        .unwrap();
    let text = String::from_utf8_lossy(&bytes).into_owned();
    let json = serde_json::from_str(&text).ok();
    (text, json)
}

fn post_json(body: &str) -> Request {
    Request::post("/x")
        .header("content-type", "application/json")
        .body(Body::from(body.to_owned()))
        .unwrap()
}

#[tokio::test]
async fn rate_limit_rejects_over_count_with_default_message() {
    let store = Shared::default();
    let limit = RateLimit::new().time(10, TimeUnit::Seconds).count(2);
    let (app, calls) = build(rate_limit(post(ok), limit), Some(&store));

    assert_eq!(send(&app, post_json("{}")).await.0, "ok");
    assert_eq!(send(&app, post_json("{}")).await.0, "ok");
    let (_, body) = send(&app, post_json("{}")).await;
    let body = body.unwrap();
    assert_eq!(body["code"], 429);
    assert_eq!(body["msg"], "请求过于频繁，请稍后重试");
    assert_eq!(
        calls.load(Ordering::SeqCst),
        2,
        "被限流的请求不进入 handler"
    );
    // 窗口与次数原样交给存储
    assert_eq!(
        store.0.windows.lock().unwrap()[0],
        (2, 10, TimeUnit::Seconds)
    );
}

#[tokio::test]
async fn rate_limit_uses_custom_message_unless_blank() {
    for (message, expected) in [
        ("慢一点", "慢一点"),
        ("", "请求过于频繁，请稍后重试"),
        ("   ", "请求过于频繁，请稍后重试"),
    ] {
        let store = Shared::default();
        let limit = RateLimit::new().count(0).message(message);
        let (app, _) = build(rate_limit(post(ok), limit), Some(&store));
        let body = send(&app, post_json("{}")).await.1.unwrap();
        assert_eq!(body["code"], 429);
        assert_eq!(body["msg"], expected);
    }
}

/// Java 默认：1 秒内 100 次、全局级别。
#[test]
fn defaults_match_java_annotations() {
    let limit = RateLimit::new();
    assert_eq!(
        (limit.time, limit.time_unit, limit.count),
        (1, TimeUnit::Seconds, 100)
    );
    assert!(limit.message.is_empty());
    assert!(matches!(limit.key_resolver, KeyResolver::Default));
    let idempotent = Idempotent::new();
    assert_eq!(
        (idempotent.timeout, idempotent.time_unit),
        (1, TimeUnit::Seconds)
    );
    assert_eq!(idempotent.message, "重复请求，请稍后重试");
    assert!(matches!(idempotent.key_resolver, KeyResolver::Default));
    assert!(idempotent.delete_key_when_exception);
}

#[tokio::test]
async fn key_resolver_decides_who_shares_a_counter() {
    // 全局：同一参数共用一个计数；参数不同各算各的
    let store = Shared::default();
    let (app_default, _) = build(
        rate_limit(post(ok), RateLimit::new().count(1)),
        Some(&store),
    );
    assert_eq!(
        send(&app_default, post_json(r#"{"a":1,"b":2}"#)).await.0,
        "ok"
    );
    assert_eq!(
        send(&app_default, post_json(r#"{"b":2,"a":1}"#))
            .await
            .1
            .unwrap()["code"],
        429
    );
    assert_eq!(send(&app_default, post_json(r#"{"a":9}"#)).await.0, "ok");

    // 用户级别：不同用户各一个计数
    let store = Shared::default();
    let limit = RateLimit::new().count(1).key_resolver(KeyResolver::User);
    let (app_user, _) = build(rate_limit(post(ok), limit), Some(&store));
    let as_user = |id: i64| {
        let mut request = post_json("{}");
        request.extensions_mut().insert(user(id));
        request
    };
    assert_eq!(send(&app_user, as_user(1)).await.0, "ok");
    assert_eq!(send(&app_user, as_user(2)).await.0, "ok");
    assert_eq!(send(&app_user, as_user(1)).await.1.unwrap()["code"], 429);

    // 客户端 IP 级别：取 X-Forwarded-For
    let store = Shared::default();
    let limit = RateLimit::new()
        .count(1)
        .key_resolver(KeyResolver::ClientIp);
    let (app_ip, _) = build(rate_limit(post(ok), limit), Some(&store));
    let from = |ip: &str| {
        Request::post("/x")
            .header("X-Forwarded-For", ip)
            .body(Body::empty())
            .unwrap()
    };
    assert_eq!(send(&app_ip, from("10.0.0.1")).await.0, "ok");
    assert_eq!(send(&app_ip, from("10.0.0.2")).await.0, "ok");
    assert_eq!(
        send(&app_ip, from("10.0.0.1")).await.1.unwrap()["code"],
        429
    );

    // 自定义：键就是闭包的结果，不做 MD5，存储拿到未加前缀的原值
    let store = Shared::default();
    let limit = RateLimit::new()
        .count(1)
        .key_resolver(KeyResolver::expression(|ctx| ctx.json_str("/mobile")));
    let (app_expression, _) = build(rate_limit(post(ok), limit), Some(&store));
    assert_eq!(
        send(&app_expression, post_json(r#"{"mobile":"138"}"#))
            .await
            .0,
        "ok"
    );
    assert_eq!(
        send(&app_expression, post_json(r#"{"mobile":"138","x":1}"#))
            .await
            .1
            .unwrap()["code"],
        429
    );
    assert_eq!(
        store.0.acquired.lock().unwrap().keys().collect::<Vec<_>>(),
        ["138"]
    );
}

#[tokio::test]
async fn request_body_still_reaches_the_handler() {
    let store = Shared::default();
    let (app, _) = build(rate_limit(post(echo), RateLimit::new()), Some(&store));
    assert_eq!(send(&app, post_json(r#"{"a": 1}"#)).await.0, r#"{"a": 1}"#);
}

#[tokio::test]
async fn missing_protection_or_failing_store_is_a_system_error() {
    let (app_missing, calls) = build(rate_limit(post(ok), RateLimit::new()), None);
    assert_eq!(
        send(&app_missing, post_json("{}")).await.1.unwrap()["code"],
        500
    );
    let (app_missing, _) = build(idempotent(post(ok), Idempotent::new()), None);
    assert_eq!(
        send(&app_missing, post_json("{}")).await.1.unwrap()["code"],
        500
    );
    assert_eq!(calls.load(Ordering::SeqCst), 0);

    let store = Shared::default();
    store.failing();
    let (app_limit, calls) = build(rate_limit(post(ok), RateLimit::new()), Some(&store));
    assert_eq!(
        send(&app_limit, post_json("{}")).await.1.unwrap()["code"],
        500
    );
    let (app_idempotent, _) = build(idempotent(post(ok), Idempotent::new()), Some(&store));
    assert_eq!(
        send(&app_idempotent, post_json("{}")).await.1.unwrap()["code"],
        500
    );
    assert_eq!(calls.load(Ordering::SeqCst), 0, "存储故障时不放行");
}

#[tokio::test]
async fn idempotent_rejects_repeats_with_code_900() {
    let store = Shared::default();
    let (app, calls) = build(idempotent(post(ok), Idempotent::new()), Some(&store));
    assert_eq!(send(&app, post_json(r#"{"a":1}"#)).await.0, "ok");
    let body = send(&app, post_json(r#"{"a":1}"#)).await.1.unwrap();
    assert_eq!(body["code"], 900);
    assert_eq!(body["msg"], "重复请求，请稍后重试");
    // 参数不同不算重复
    assert_eq!(send(&app, post_json(r#"{"a":2}"#)).await.0, "ok");
    assert_eq!(calls.load(Ordering::SeqCst), 2);
    // 成功不删除 Key
    assert!(store.0.deleted.lock().unwrap().is_empty());

    let store = Shared::default();
    let config = Idempotent::new().message("正在提交中");
    let (app, _) = build(idempotent(post(ok), config), Some(&store));
    send(&app, post_json("{}")).await;
    assert_eq!(
        send(&app, post_json("{}")).await.1.unwrap()["msg"],
        "正在提交中"
    );
}

#[tokio::test]
async fn idempotent_deletes_key_when_handler_fails() {
    // 默认删除：失败后同样的请求可以再进来
    let store = Shared::default();
    let (app_delete, calls) = build(idempotent(post(fail), Idempotent::new()), Some(&store));
    let first = send(&app_delete, post_json("{}")).await.1.unwrap();
    assert_eq!(
        (first["code"].as_i64(), first["msg"].as_str()),
        (Some(1_001_000_000), Some("业务失败"))
    );
    let second = send(&app_delete, post_json("{}")).await.1.unwrap();
    assert_eq!(
        second["code"], 1_001_000_000,
        "Key 已删除，请求再次进入 handler"
    );
    assert_eq!(calls.load(Ordering::SeqCst), 2);
    assert_eq!(store.0.deleted.lock().unwrap().len(), 2);

    // deleteKeyWhenException = false：失败后仍然占着
    let store = Shared::default();
    let config = Idempotent::new().delete_key_when_exception(false);
    let (app_keep, calls) = build(idempotent(post(fail), config), Some(&store));
    send(&app_keep, post_json("{}")).await;
    assert_eq!(
        send(&app_keep, post_json("{}")).await.1.unwrap()["code"],
        900
    );
    assert_eq!(calls.load(Ordering::SeqCst), 1);
    assert!(store.0.deleted.lock().unwrap().is_empty());
}

#[tokio::test]
async fn limit_and_idempotent_compose() {
    let store = Shared::default();
    let route = idempotent(
        rate_limit(post(ok), RateLimit::new().count(10)),
        Idempotent::new(),
    );
    let (app, calls) = build(route, Some(&store));
    assert_eq!(send(&app, post_json("{}")).await.0, "ok");
    assert_eq!(send(&app, post_json("{}")).await.1.unwrap()["code"], 900);
    assert_eq!(calls.load(Ordering::SeqCst), 1);
}

/// 真实 Redis：路由层 + Lua，两种拦截各走一遍。键由闭包给出，结束时按键删除。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_REDIS_URL 指向专用 Redis"]
async fn redis_end_to_end() {
    use ::redis::AsyncCommands;

    let url = std::env::var("YUDAO_TEST_REDIS_URL").unwrap();
    let mut redis = crate::redis::connect(&url).await.unwrap();
    let unique = uuid::Uuid::new_v4().simple().to_string();
    let limit_key = format!("e2e-limit-{unique}");
    let idem_key = format!("e2e-idem-{unique}");

    let calls = Arc::new(AtomicUsize::new(0));
    let limit_key_for_route = limit_key.clone();
    let idem_key_for_route = idem_key.clone();
    let router = Router::new()
        .route(
            "/limit",
            rate_limit(
                post(ok),
                RateLimit::new()
                    .time(30, TimeUnit::Seconds)
                    .count(2)
                    .message("太快了")
                    .key_resolver(KeyResolver::expression(move |_| {
                        Some(limit_key_for_route.clone())
                    })),
            ),
        )
        .route(
            "/idem",
            idempotent(
                post(fail),
                Idempotent::new()
                    .timeout(30, TimeUnit::Seconds)
                    .key_resolver(KeyResolver::expression(move |_| {
                        Some(idem_key_for_route.clone())
                    })),
            ),
        )
        .layer(Extension(Arc::clone(&calls)))
        .layer(Extension(Protection::redis(redis.clone())));
    let request = |path: &str| Request::post(path).body(Body::empty()).unwrap();

    assert_eq!(send(&router, request("/limit")).await.0, "ok");
    assert_eq!(send(&router, request("/limit")).await.0, "ok");
    let body = send(&router, request("/limit")).await.1.unwrap();
    assert_eq!(
        (body["code"].as_i64(), body["msg"].as_str()),
        (Some(429), Some("太快了"))
    );
    assert_eq!(calls.load(Ordering::SeqCst), 2);

    // handler 失败：Key 被删除，第二次仍进入 handler
    for _ in 0..2 {
        let body = send(&router, request("/idem")).await.1.unwrap();
        assert_eq!(body["code"], 1_001_000_000);
    }
    assert_eq!(calls.load(Ordering::SeqCst), 4);
    let exists: bool = redis
        .exists(format!("idempotent:{idem_key}"))
        .await
        .unwrap();
    assert!(!exists);

    let keys = crate::protection::ratelimiter::dao::redis_keys(&limit_key);
    let _: i64 = redis.del(&keys[..]).await.unwrap();
}
