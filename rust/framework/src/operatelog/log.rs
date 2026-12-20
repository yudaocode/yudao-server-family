//! 待写入的操作日志，对应 Java `OperateLogCreateReqDTO` 中由 `@LogRecord` 决定的部分。

/// 一条待写入的操作日志，对应 Java `OperateLogCreateReqDTO` 中由注解决定的部分。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OperateLog {
    pub log_type: &'static str,
    pub sub_type: &'static str,
    pub biz_id: i64,
    pub action: String,
}
