//! Tomcat 与 Spring Security `StrictHttpFirewall` 的请求目标检查。
//!
//! 连接器已经拒绝无法解析成 HTTP URI 的请求。这里保留 Java 基线在应用层可观察的
//! 方法与路径边界，并在路由、CORS、访问日志和认证之前返回空响应。

use axum::body::Body;
use axum::http::{Method, Request, StatusCode};
use axum::middleware::Next;
use axum::response::Response;

const ALLOWED_METHODS: [Method; 7] = [
    Method::DELETE,
    Method::GET,
    Method::HEAD,
    Method::OPTIONS,
    Method::PATCH,
    Method::POST,
    Method::PUT,
];

/// 原始路径中由 Tomcat 或 StrictHttpFirewall 拒绝的片段，不区分大小写。
const REJECTED_FRAGMENTS: [&str; 11] = [
    "%2f", "%3b", ";", "%2e", "%5c", "%25", "%00", "%0a", "%0d", "%e2%80%a8",
    "%e2%80%a9",
];

/// 在路径或查询串中必须百分号编码的 ASCII 字符。
const UNSAFE_UNENCODED: &[u8] = b"\"#<>[\\]^`{|}";

/// 在 Axum 路由之前执行请求目标检查，对应 Java 的 Tomcat 连接器与
/// Spring Security `StrictHttpFirewall`。拒绝请求返回空的 400，CONNECT 返回 501。
pub async fn request_firewall(request: Request<Body>, next: Next) -> Response {
    let target = request
        .uri()
        .path_and_query()
        .map_or_else(|| request.uri().path().to_owned(), |value| value.as_str().to_owned());
    if let Some(status) = rejected_status(request.method(), &target) {
        return Response::builder()
            .status(status)
            .body(Body::empty())
            .expect("防火墙空响应构造不会失败");
    }
    next.run(request).await
}

fn rejected_status(method: &Method, target: &str) -> Option<StatusCode> {
    if method == Method::CONNECT {
        return Some(StatusCode::NOT_IMPLEMENTED);
    }
    if !ALLOWED_METHODS.iter().any(|allowed| allowed == method) {
        return Some(StatusCode::BAD_REQUEST);
    }
    let path = target.split_once('?').map_or(target, |(path, _)| path);
    if !path.starts_with('/') || has_unsafe_unencoded(target) || has_bad_escape(target) {
        return Some(StatusCode::BAD_REQUEST);
    }
    let lower = path.to_ascii_lowercase();
    if REJECTED_FRAGMENTS
        .iter()
        .any(|fragment| lower.contains(fragment))
        || !is_normalized_path(path)
    {
        return Some(StatusCode::BAD_REQUEST);
    }
    None
}

fn has_unsafe_unencoded(target: &str) -> bool {
    target
        .as_bytes()
        .iter()
        .any(|byte| *byte < 0x20 || *byte >= 0x7f || UNSAFE_UNENCODED.contains(byte))
}

fn has_bad_escape(target: &str) -> bool {
    let bytes = target.as_bytes();
    bytes.iter().enumerate().any(|(index, byte)| {
        *byte == b'%'
            && (index + 2 >= bytes.len()
                || !bytes[index + 1].is_ascii_hexdigit()
                || !bytes[index + 2].is_ascii_hexdigit())
    })
}

fn is_normalized_path(path: &str) -> bool {
    if path.contains("//") {
        return false;
    }
    path.split('/').all(|segment| segment != "." && segment != "..")
}

#[cfg(test)]
mod tests {
    use super::rejected_status;
    use axum::http::{Method, StatusCode};

    #[test]
    fn rejects_tomcat_and_strict_firewall_paths() {
        let cases = [
            ("/a//b", StatusCode::BAD_REQUEST),
            ("/a/./b", StatusCode::BAD_REQUEST),
            ("/a/../b", StatusCode::BAD_REQUEST),
            ("/a%2Fb", StatusCode::BAD_REQUEST),
            ("/a%5Cb", StatusCode::BAD_REQUEST),
            ("/a;%3Fb", StatusCode::BAD_REQUEST),
            ("/a%25b", StatusCode::BAD_REQUEST),
            ("/a%2", StatusCode::BAD_REQUEST),
            ("/a/%E2%80%A8b", StatusCode::BAD_REQUEST),
            ("/a/%E2%80%A9b", StatusCode::BAD_REQUEST),
            ("/a?x=%25", StatusCode::OK),
            ("/a?x=<", StatusCode::BAD_REQUEST),
            ("/a?x=ok", StatusCode::OK),
            ("not-a-path", StatusCode::BAD_REQUEST),
            ("/ok", StatusCode::OK),
        ];
        for (target, expected) in cases {
            assert_eq!(
                rejected_status(&Method::GET, target).unwrap_or(StatusCode::OK),
                expected,
                "{target}"
            );
        }
    }

    #[test]
    fn rejects_unsupported_methods_and_connect() {
        assert_eq!(
            rejected_status(&Method::TRACE, "/ok"),
            Some(StatusCode::BAD_REQUEST)
        );
        assert_eq!(
            rejected_status(&Method::CONNECT, "/ok"),
            Some(StatusCode::NOT_IMPLEMENTED)
        );
        assert_eq!(rejected_status(&Method::POST, "/ok"), None);
    }
}
