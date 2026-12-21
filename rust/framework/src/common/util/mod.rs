//! 跨组件、无专有领域的基础工具，按数据类型分子模块：
//! - `json`、`time`：JSON 线格式与时间换算，用户明确批准归入 util。`time` 持有进程级服务端时区
//!   （单一状态，由 server 启动时显式初始化）。
//! - `str`：纯字符串助手，只收已在多个组件重复的实现。
//! - `long_set`：Java `Set<Long>`（`HashSet`）的成员与遍历顺序，请求绑定、JSON 列与差集共用。
//!
//! 带领域语义的留在各自模块，例如邮箱格式：`validation` 按 Hibernate `@Email`，system 邮件按 Hutool
//! `Validator.isEmail`，两者不同。

pub mod json;
pub mod long_set;
pub mod str;
pub mod time;
