use std::convert::Infallible;
use std::net::SocketAddr;

use axum::extract::{ConnectInfo, FromRequestParts};
use axum::http::header::USER_AGENT;
use axum::http::request::Parts;

/// 客户端 IP 与 UA，对应 Java `ServletUtils.getClientIP` / `getUserAgent`。
///
/// IP 依次取 `X-Forwarded-For`、`X-Real-IP`、`Proxy-Client-IP`、`WL-Proxy-Client-IP`、
/// `HTTP_CLIENT_IP`、`HTTP_X_FORWARDED_FOR` 里第一个非 `unknown` 的值（多值取第一个），都没有时取连接地址。
#[derive(Debug, Clone, Default)]
pub struct ClientInfo {
    pub ip: String,
    pub user_agent: String,
}

const IP_HEADERS: [&str; 6] = [
    "X-Forwarded-For",
    "X-Real-IP",
    "Proxy-Client-IP",
    "WL-Proxy-Client-IP",
    "HTTP_CLIENT_IP",
    "HTTP_X_FORWARDED_FOR",
];

impl<S: Send + Sync> FromRequestParts<S> for ClientInfo {
    type Rejection = Infallible;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        let from_header = IP_HEADERS.iter().find_map(|name| {
            parts
                .headers
                .get(*name)
                .and_then(|value| value.to_str().ok())
                .and_then(|value| {
                    value
                        .split(',')
                        .map(str::trim)
                        .find(|ip| !ip.is_empty() && !ip.eq_ignore_ascii_case("unknown"))
                        .map(ToOwned::to_owned)
                })
        });
        let ip = from_header.unwrap_or_else(|| {
            parts
                .extensions
                .get::<ConnectInfo<SocketAddr>>()
                .map(|info| info.0.ip().to_string())
                .unwrap_or_default()
        });
        let user_agent = parts
            .headers
            .get(USER_AGENT)
            .and_then(|value| value.to_str().ok())
            .unwrap_or_default()
            .to_owned();
        Ok(Self { ip, user_agent })
    }
}

/// 请求方法、路径与客户端信息，供操作日志使用（Java `request.getMethod()`、`getRequestURI()`）。
#[derive(Debug, Clone, Default)]
pub struct RequestMeta {
    pub method: String,
    /// 完整路径，不含查询串。
    pub url: String,
    pub client: ClientInfo,
}

impl<S: Send + Sync> FromRequestParts<S> for RequestMeta {
    type Rejection = Infallible;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, Self::Rejection> {
        let client = ClientInfo::from_request_parts(parts, state).await?;
        let url = parts
            .extensions
            .get::<crate::security::RequestPath>()
            .map(|path| path.0.clone())
            .unwrap_or_else(|| parts.uri.path().to_owned());
        Ok(Self {
            method: parts.method.to_string(),
            url,
            client,
        })
    }
}
