//! 手写校验规则，对应 Java Bean Validation 注解与 yudao 自定义注解。
//!
//! 用 [`Violations`] 逐字段登记，同一字段的多个失败规则按登记顺序全部保留（Java Bean Validation 同样
//! 返回全部违规，顺序不确定）。HTTP 校验失败只取一条（见 [`crate::web::ValidatedJson`]，按字段名排序取
//! 第一个字段的第一条）；需要完整违规组的场景（如用户导入的逐行原因）读取全部。结果是
//! `validator::ValidationErrors`，可直接配合 [`crate::web::ValidatedJson`] / [`crate::web::ValidatedQuery`]。

mod rules;
mod violations;

pub use rules::{
    email, in_enum, in_enum_message, length, mobile, not_blank, not_empty, pattern, telephone, url,
};
pub use violations::Violations;
