/// 错误码：数值与文案与 Java 的 `ErrorCode` 一致。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ErrorCode {
    pub code: i32,
    pub msg: &'static str,
}

impl ErrorCode {
    pub const fn new(code: i32, msg: &'static str) -> Self {
        Self { code, msg }
    }
}

/// 全局错误码，取值见 Java `GlobalErrorCodeConstants`。只列出已用到的项。
pub mod global {
    use super::ErrorCode;

    pub const SUCCESS: ErrorCode = ErrorCode::new(0, "成功");
    pub const BAD_REQUEST: ErrorCode = ErrorCode::new(400, "请求参数不正确");
    pub const UNAUTHORIZED: ErrorCode = ErrorCode::new(401, "账号未登录");
    pub const FORBIDDEN: ErrorCode = ErrorCode::new(403, "没有该操作权限");
    pub const NOT_FOUND: ErrorCode = ErrorCode::new(404, "请求未找到");
    pub const METHOD_NOT_ALLOWED: ErrorCode = ErrorCode::new(405, "请求方法不正确");
    pub const LOCKED: ErrorCode = ErrorCode::new(423, "请求失败，请稍后重试");
    pub const TOO_MANY_REQUESTS: ErrorCode = ErrorCode::new(429, "请求过于频繁，请稍后重试");
    pub const INTERNAL_SERVER_ERROR: ErrorCode = ErrorCode::new(500, "系统异常");
    pub const NOT_IMPLEMENTED: ErrorCode = ErrorCode::new(501, "功能未实现/未开启");
    pub const ERROR_CONFIGURATION: ErrorCode = ErrorCode::new(502, "错误的配置项");
    pub const REPEATED_REQUESTS: ErrorCode = ErrorCode::new(900, "重复请求，请稍后重试");
    pub const DEMO_DENY: ErrorCode = ErrorCode::new(901, "演示模式，禁止写操作");
    pub const UNKNOWN: ErrorCode = ErrorCode::new(999, "未知错误");
}
