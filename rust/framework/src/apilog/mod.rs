//! API 访问日志与错误日志，对应 Java `ApiAccessLogFilter` 与 `GlobalExceptionHandler#createExceptionLog`。
//!
//! 中间件放在认证层外面，只处理 `/admin-api`、`/app-api` 开头的请求。写入由 infra 实现
//! [`ApiLogWriter`]，server 注入；写入异步执行（Java `@Async`），失败只记日志。
//!
//! 请求体只旁路复制、不预读：处理器读到的字节流与未挂日志时完全相同（大小限制、读取错误都由处理器
//! 自己的提取器处理），日志只复制 JSON 与 `application/x-www-form-urlencoded` 请求体的前
//! `MAX_BODY_BYTES`（1 MB）字节。JSON 记入 `body`；表单字段排在查询参数之后并入 `query`（Java
//! `ServletUtils.getParamMap` 取 `getParameterMap`，POST 由容器解析表单，PUT/PATCH/DELETE 经 Spring
//! `FormContentFilter` 合并）。超过上限、读取失败或处理器没有读请求体时，日志的 `body` 为 null、`query`
//! 不含表单字段。查询参数与表单字段经同一份脱敏（`SANITIZE_KEYS` 与路由追加的字段，含方括号别名）。
//!
//! 处理器元数据按 Java：匹配到处理器（[`HandlerResolved`]）时，`operate_module`、`operate_name` 与
//! `@ApiAccessLog` 的开关、操作分类、追加脱敏字段取 Java 路由表（`routes_gen.rs`，`gen_routes.py` 从固定 Java
//! 控制器生成）；`operate_type` 没有注解时按 HTTP 方法推断（HEAD 为 OTHER）。过滤器阶段结束（未登录、租户
//! 校验失败）与没有匹配到路由（404、405）时三列都不写。
//!
//! 与 Java 的差异（见 rust/DIFF.md）：
//! - 错误日志的异常类名、文件、方法、行号和堆栈取不到，写错误类型名和错误链。
//! - 处理器之前就被拒绝的请求（未登录、无权限）没有读请求体，日志 `body` 为 null、`query` 不含表单字段；
//!   Java `CacheRequestBodyFilter` 先缓存了全部正文，表单参数在过滤器里就能取到。
//! - 认证接口用 [`with_sanitize_keys`] 追加删除一次性验证码、社交授权码等字段，家族约定多删的键（参数配置的
//!   `value`、文件登记的 `url`、客户端密钥等）按请求路径删除，Java 原样记录。
//! - `SANITIZE_KEYS` 多一个 `accessTokens`（令牌管理批量强制退出的参数），Java 原样记录。
//!
//! 文件：`access`（访问日志的数据与路由级设置）、`error`（错误日志的数据）、`middleware`（中间件、
//! 请求体复制与脱敏）、`operate_type`（操作分类）、`routes`（Java 路由表的查询与家族多删键）。

mod access;
mod error;
mod middleware;
pub mod operate_type;
pub mod routes;
#[rustfmt::skip]
mod routes_gen;

pub use access::{
    AccessLogDisabled, AccessLogOperateType, AccessLogSanitizeKeys, ApiAccessLog, HandlerResolved,
    ResultMeta, with_operate_type, with_sanitize_keys, without_access_log,
};
pub use error::{ApiErrorLog, InternalErrorInfo};
pub use middleware::{ApiLog, ApiLogWriter, api_log};
