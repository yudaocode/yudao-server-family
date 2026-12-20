//! 操作日志的数据与字段差异，对应 Java `@LogRecord`（mzt-biz-log 3.0.6）与 `@DiffLogField`。
//!
//! 按 rust/AGENTS.md 第 7、10 节：业务 service 在事务内只生成 [`OperateLog`]，最外层 service
//! 确认提交成功后再写入；回滚时不写。这里用普通函数实现，没有引入 `#[log_record]` 宏。
//!
//! 差异文案取 mzt-biz-log 的默认模板（项目没有覆盖 `mzt.log.record`）：
//! - 修改：`【字段】从【旧】修改为【新】`；旧值为空：`【字段】从【空】修改为【新】`；
//!   新值为空：`删除了【字段】：【旧】`；
//! - 集合：`【字段】添加了【a，b】`、`【字段】删除了【x】`、`【字段】添加了【a】删除了【x】`；
//! - 字段之间用 `；` 分隔。字段顺序按 Java 属性名的字母序（java-object-diff 按 Introspector 遍历，
//!   未在运行中的 Java 上逐字核对，见 rust/DIFF.md）。

mod diff;
mod log;

pub use self::log::OperateLog;
pub use diff::Diff;
