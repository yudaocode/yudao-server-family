//! 明确共享的通用职责（根规范第 9.2 节）：公共枚举、异常与错误码、分页与统一结果、通用校验、基础工具。
//! 不作笼统的收纳包，带领域语义的能力按领域建模块。

pub mod enums;
pub mod exception;
pub mod pojo;
pub mod util;
pub mod validation;
