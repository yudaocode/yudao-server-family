//! Java 路由的访问日志元数据：控制器类上的 `@Tag(name)`、方法上的 `@Operation(summary)` 与 `@ApiAccessLog`
//! （`ApiAccessLogFilter#buildApiAccessLog` 的来源）。表由 `gen_routes.py` 从固定 Java 源码生成（`routes_gen.rs`），
//! 与 Go 参照的 `routes_gen.go` 逐条一致。

use axum::http::Method;

use super::routes_gen::JAVA_ROUTES;

/// 一条 Java 路由在访问日志里的元数据。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct JavaRoute {
    /// `operate_module`：`@Tag.name`。
    pub module: &'static str,
    /// `operate_name`：`@Operation.summary`。
    pub name: &'static str,
    /// `@ApiAccessLog(operateType)` 的第一个值；-1 表示按 HTTP 方法推断。
    pub operate_type: i16,
    /// `@ApiAccessLog(enable = false)`：不记访问日志。
    pub disabled: bool,
    /// `@ApiAccessLog(requestEnable = false)`：访问日志不记 `request_params`（错误日志照常记）。
    pub request_disabled: bool,
    /// `@ApiAccessLog(sanitizeKeys)`：在默认脱敏字段之外再删除的键。
    pub sanitize_keys: &'static [&'static str],
    /// 方法或控制器类上有 `@TenantIgnore`：路径登记进 `yudao.tenant.ignore-urls`（不分方法）。
    pub tenant_ignore: bool,
}

/// 请求路径是否落在 `@TenantIgnore` 路由的路径上，对应 `TenantSecurityWebFilter#isIgnoreUrl`：Java 启动时把
/// `@TenantIgnore` 处理器的路径模式登记进 `yudao.tenant.ignore-urls`，按 `AntPathMatcher` 匹配、不分方法。
/// 用于没有匹配到处理器（405、404）时判断要不要校验租户；匹配到路由时以路由组的访问规则为准。
pub fn is_tenant_ignore_path(path: &str) -> bool {
    JAVA_ROUTES.iter().any(|(key, route)| {
        route.tenant_ignore
            && key
                .split_once(' ')
                .is_some_and(|(_, pattern)| ant_match(pattern, path))
    })
}

/// `AntPathMatcher#match` 在 Java 路由用到的写法上的语义（同 Go 参照 `antMatch`）：按 `/` 分段、忽略空段，
/// 字面段逐段相等，`{参数}` 匹配一个段，`**` 匹配其余部分；段都匹配时要求两者是否以 `/` 结尾一致。
fn ant_match(pattern: &str, path: &str) -> bool {
    if pattern.starts_with('/') != path.starts_with('/') {
        return false;
    }
    let pattern_parts: Vec<&str> = pattern.split('/').filter(|part| !part.is_empty()).collect();
    let path_parts: Vec<&str> = path.split('/').filter(|part| !part.is_empty()).collect();
    for (index, part) in pattern_parts.iter().enumerate() {
        if part.starts_with("**") {
            return true;
        }
        let Some(actual) = path_parts.get(index) else {
            return false;
        };
        let variable = part.starts_with('{') && part.ends_with('}');
        if !variable && part != actual {
            return false;
        }
    }
    pattern_parts.len() == path_parts.len() && pattern.ends_with('/') == path.ends_with('/')
}

/// 按 HTTP 方法与 axum 路由模式（含 `/admin-api`、`/app-api` 前缀）查 Java 路由。HEAD 由 GET 映射处理（Spring
/// 没有单独的 HEAD 映射），按 GET 查。没有同一模式时再按模式加 `/**` 查：Spring 结尾的 `/**` 也匹配零段。
pub fn lookup(method: &Method, pattern: &str) -> Option<&'static JavaRoute> {
    let method = if method == Method::HEAD {
        Method::GET
    } else {
        method.clone()
    };
    let key = format!("{method} {}", spring_pattern(pattern));
    find(&key).or_else(|| {
        if key.ends_with("/**") {
            None
        } else {
            find(&format!("{key}/**"))
        }
    })
}

fn find(key: &str) -> Option<&'static JavaRoute> {
    JAVA_ROUTES
        .binary_search_by(|(candidate, _)| candidate.as_bytes().cmp(key.as_bytes()))
        .ok()
        .map(|index| &JAVA_ROUTES[index].1)
}

/// axum 路由模式换成 Spring 写法：结尾的 `{*rest}` → `**`，`{id}` 两边相同。
fn spring_pattern(pattern: &str) -> String {
    pattern
        .split('/')
        .map(|part| match part {
            "{config_id}" => "{configId}",
            _ if part.starts_with("{*") => "**",
            _ => part,
        })
        .collect::<Vec<_>>()
        .join("/")
}

/// 家族约定在 Java 注解之外有意多删的键（同 Go 参照 `familySanitizeKeys`），Java 这些接口没有
/// `@ApiAccessLog(sanitizeKeys)`，会原样记下：
/// - 参数配置的创建与修改不记 `value`：可能是不可见配置里的凭据；
/// - 文件登记不记 `url`：前端直传后登记的地址可能带预签名查询串或用户信息；
/// - 社交登录、绑定不记授权码与 state，社交客户端与 OAuth2 客户端的写入不记密钥，批量删除令牌不记令牌；
/// - 短信登录、找回密码不记短信验证码。
///
/// 只用于脱敏，与是否匹配到处理器无关，按规整后的请求路径比较、不看方法：认证、租户校验提前结束、没有匹配到
/// 路由（404、405）时同样删除。这些路径在 Java 里各只有一个方法的处理器，按路径比较与按方法加路径相同。
const FAMILY_SANITIZE_KEYS: [(&str, &[&str]); 14] = [
    ("/admin-api/infra/config/create", &["value"]),
    ("/admin-api/infra/config/update", &["value"]),
    ("/admin-api/infra/file/create", &["url"]),
    ("/app-api/infra/file/create", &["url"]),
    (
        "/admin-api/system/auth/login",
        &["socialCode", "socialState"],
    ),
    ("/admin-api/system/auth/social-login", &["code", "state"]),
    ("/admin-api/system/social-user/bind", &["code", "state"]),
    ("/admin-api/system/social-client/create", &["clientSecret"]),
    ("/admin-api/system/social-client/update", &["clientSecret"]),
    ("/admin-api/system/oauth2-client/create", &["secret"]),
    ("/admin-api/system/oauth2-client/update", &["secret"]),
    (
        "/admin-api/system/oauth2-token/delete-list",
        &["accessTokens"],
    ),
    ("/admin-api/system/auth/sms-login", &["code"]),
    ("/admin-api/system/auth/reset-password", &["code"]),
];

/// 请求路径对应的家族多删键（见 [`FAMILY_SANITIZE_KEYS`]），没有时为空。
pub fn family_sanitize_keys(path: &str) -> &'static [&'static str] {
    let path = clean_path(path);
    FAMILY_SANITIZE_KEYS
        .iter()
        .find(|(rule, _)| *rule == path)
        .map(|(_, keys)| *keys)
        .unwrap_or_default()
}

/// 规整请求路径（Go `path.Clean`）：合并连续的 `/`，去掉 `.` 段，`..` 回退一段，去掉结尾的 `/`。
fn clean_path(path: &str) -> String {
    let mut parts: Vec<&str> = Vec::new();
    for part in path.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop();
            }
            part => parts.push(part),
        }
    }
    format!("/{}", parts.join("/"))
}

/// 每条 Java 路由的操作分类：注解指定时取指定值，否则按 HTTP 方法推断（HEAD 等其它方法为 OTHER）。
pub fn operate_type_of(route: Option<&JavaRoute>, method: &Method) -> i16 {
    if let Some(route) = route
        && route.operate_type >= 0
    {
        return route.operate_type;
    }
    match *method {
        Method::GET => super::operate_type::GET,
        Method::POST => super::operate_type::CREATE,
        Method::PUT => super::operate_type::UPDATE,
        Method::DELETE => super::operate_type::DELETE,
        _ => super::operate_type::OTHER,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn table_sorted_and_unique() {
        assert_eq!(JAVA_ROUTES.len(), 333);
        assert!(
            JAVA_ROUTES
                .windows(2)
                .all(|pair| pair[0].0.as_bytes() < pair[1].0.as_bytes())
        );
    }

    #[test]
    fn lookup_by_method_and_pattern() {
        let info = lookup(&Method::GET, "/admin-api/system/auth/get-permission-info").unwrap();
        assert_eq!(
            (info.module, info.name),
            ("管理后台 - 认证", "获取登录用户的权限信息")
        );
        // HEAD 按 GET 查，操作分类按实际方法推断
        let head = lookup(&Method::HEAD, "/admin-api/system/auth/get-permission-info");
        assert_eq!(head, Some(info));
        assert_eq!(
            operate_type_of(head, &Method::HEAD),
            super::super::operate_type::OTHER
        );
        assert!(lookup(&Method::PUT, "/admin-api/system/auth/get-permission-info").is_none());
        // 结尾的 `{*path}` 对应 Spring `/**`，不带尾段的路由同样按 `/**` 查
        let download = lookup(
            &Method::GET,
            "/admin-api/infra/file/{config_id}/get/{*path}",
        )
        .unwrap();
        assert_eq!(
            lookup(&Method::GET, "/admin-api/infra/file/{configId}/get"),
            Some(download)
        );
        // 注解指定的开关与操作分类
        let unread = lookup(
            &Method::GET,
            "/admin-api/system/notify-message/get-unread-count",
        )
        .unwrap();
        assert!(unread.disabled);
        let export = lookup(&Method::GET, "/admin-api/system/user/export-excel").unwrap();
        assert_eq!(
            operate_type_of(Some(export), &Method::GET),
            super::super::operate_type::EXPORT
        );
        let register = lookup(&Method::POST, "/admin-api/system/auth/register").unwrap();
        assert!(!register.request_disabled);
        let qr = lookup(&Method::POST, "/admin-api/system/auth/create-qrcode").unwrap();
        assert!(qr.request_disabled);
    }

    #[test]
    fn family_keys_by_clean_path() {
        assert_eq!(
            family_sanitize_keys("/admin-api/infra/config/create"),
            ["value"]
        );
        assert_eq!(
            family_sanitize_keys("//admin-api/infra/./config/create/"),
            ["value"]
        );
        assert_eq!(family_sanitize_keys("/app-api/infra/file/create"), ["url"]);
        assert!(family_sanitize_keys("/admin-api/infra/config/get").is_empty());
        assert_eq!(clean_path("/a/b/../c"), "/a/c");
    }

    #[test]
    fn tenant_ignore_paths() {
        // TenantController 的三个 @TenantIgnore 接口；不分方法、不匹配多余的尾斜杠
        assert!(is_tenant_ignore_path(
            "/admin-api/system/tenant/simple-list"
        ));
        assert!(is_tenant_ignore_path(
            "/admin-api/system/tenant/get-id-by-name"
        ));
        assert!(!is_tenant_ignore_path(
            "/admin-api/system/tenant/simple-list/"
        ));
        assert!(!is_tenant_ignore_path("/admin-api/system/tenant/page"));
        // 文件下载 `/{configId}/get/**`
        assert!(is_tenant_ignore_path("/admin-api/infra/file/1/get/a/b.png"));
        assert!(is_tenant_ignore_path("/admin-api/infra/file/1/get"));
        assert!(ant_match("/a/{id}/b", "//a/1/b"));
        assert!(!ant_match("/a/{id}/b", "/a/1/b/"));
        assert!(!ant_match("/a/b", "/a"));
    }
}
