//! 代码生成用的 Velocity 模板子集，对应 Java hutool `VelocityEngine`（Velocity 2.4.1，默认配置）。
//!
//! 支持模板里实际用到的语法：`#if/#elseif/#else/#end`、`#foreach`（含 `$foreach.count`）、`#set`、
//! `#parse`、`#macro`、`#break`、`##`/`#* *#` 注释、`#[[...]]#` 原样输出，以及引用、方法调用、
//! 算术、比较与逻辑运算。语义按 Velocity 2.4.1 实测对齐：
//!
//! - `#if` 开启空值检查：null、`false`、空串、空集合、数字 0 为假。
//! - 值为 null 的引用原样输出源码，`$!` 输出空串。
//! - `==` 两边都是数字时按数值比较，类型相同按值比较，类型不同时比较字符串形式；null 只等于 null。
//! - `#set` 右边为 null 时把变量设为 null；宏内 `#set` 非参数变量写到全局。
//! - `#foreach` 结束后循环变量与 `$foreach` 恢复为循环前的值。
//!
//! 文件：`parser`（解析成语法树）、`eval`（模板集合与求值）、`builtins`（值、对象与内置方法）。

mod builtins;
mod eval;
mod parser;

pub(crate) use builtins::{Object, Value, same_object};
pub(crate) use eval::Engine;
