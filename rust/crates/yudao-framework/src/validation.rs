//! 手写校验规则，对应 Java Bean Validation 注解与 yudao 自定义注解。
//!
//! 用 [`Violations`] 逐字段登记，同一字段的多个失败规则按登记顺序全部保留（Java Bean Validation 同样
//! 返回全部违规，顺序不确定）。HTTP 校验失败只取一条（见 [`crate::web::ValidatedJson`]，按字段名排序取
//! 第一个字段的第一条）；需要完整违规组的场景（如用户导入的逐行原因）读取全部。结果是
//! `validator::ValidationErrors`，可直接配合 [`crate::web::ValidatedJson`] / [`crate::web::ValidatedQuery`]。

use std::borrow::Cow;
use std::sync::LazyLock;

use regex::Regex;
use validator::{ValidationError, ValidationErrors};

#[derive(Default)]
pub struct Violations {
    errors: ValidationErrors,
}

impl Violations {
    pub fn new() -> Self {
        Self::default()
    }

    /// `ok` 为假时登记字段错误；同一字段的多条错误按登记顺序保留。
    pub fn check(
        &mut self,
        field: &'static str,
        ok: bool,
        message: impl Into<Cow<'static, str>>,
    ) -> &mut Self {
        if !ok {
            self.errors.add(
                field,
                ValidationError::new("invalid").with_message(message.into()),
            );
        }
        self
    }

    pub fn finish(self) -> Result<(), ValidationErrors> {
        if self.errors.is_empty() {
            Ok(())
        } else {
            Err(self.errors)
        }
    }
}

/// Hibernate `@URL`：空值通过；否则 `java.net.URL` 能解析（这里按常见协议前缀近似）。
pub fn url(value: Option<&str>) -> bool {
    static URL: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^(?i)(https?|ftp|file|jar|mailto|jrt):\S*$").expect("合法的正则")
    });
    value.is_none_or(|value| value.is_empty() || URL.is_match(value))
}

/// `@NotEmpty`（字符串）：非 null 且长度大于 0。
pub fn not_empty(value: Option<&str>) -> bool {
    value.is_some_and(|value| !value.is_empty())
}

/// `@NotBlank`：非 null 且含非空白字符。
pub fn not_blank(value: Option<&str>) -> bool {
    value.is_some_and(|value| !value.trim().is_empty())
}

/// `@Length(min, max)` / `@Size`（字符串）：null 通过；按 UTF-16 码元计数，与 Java `String#length` 一致。
pub fn length(value: Option<&str>, min: usize, max: usize) -> bool {
    value.is_none_or(|value| {
        let len = value.encode_utf16().count();
        (min..=max).contains(&len)
    })
}

/// `@Pattern`：null 通过，整串匹配（正则需自带 `^…$`）。
pub fn pattern(value: Option<&str>, regex: &Regex) -> bool {
    value.is_none_or(|value| regex.is_match(value))
}

/// `@Email`（Hibernate Validator）：null 和空串通过。这里按常见格式近似校验。
pub fn email(value: Option<&str>) -> bool {
    static EMAIL: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*$")
            .expect("合法的正则")
    });
    value.is_none_or(|value| value.is_empty() || EMAIL.is_match(value))
}

/// yudao `@Mobile`：空串和 null 通过。
pub fn mobile(value: Option<&str>) -> bool {
    static MOBILE: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^(?:(?:\+|00)86)?1(?:(?:3[\d])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[\d])|(?:9[0-3,5-9]))\d{8}$")
            .expect("合法的正则")
    });
    value.is_none_or(|value| value.is_empty() || MOBILE.is_match(value))
}

/// yudao `@Telephone`：空串和 null 通过；hutool `PhoneUtil.isTel || isPhone`。
pub fn telephone(value: Option<&str>) -> bool {
    static PATTERNS: LazyLock<Vec<Regex>> = LazyLock::new(|| {
        [
            r"^(?:010|02\d|0[3-9]\d{2})-?(?:\d{6,8})$",
            r"^(?:0|86|\+86)?1[3-9]\d{9}$",
            r"^(?:0\d{2,3}[\- ]?[0-9]\d{6,7}|[48]00[\- ]?[0-9]\d{2}[\- ]?\d{4})$",
            r"^(?:0|852|\+852)?\d{8}$",
            r"^(?:0|886|\+886)?(?:|-)09\d{8}$",
            r"^(?:0|853|\+853)?(?:|-)6\d{7}$",
        ]
        .iter()
        .map(|pattern| Regex::new(pattern).expect("合法的正则"))
        .collect()
    });
    value.is_none_or(|value| value.is_empty() || PATTERNS.iter().any(|regex| regex.is_match(value)))
}

/// yudao `@InEnum`（单值）：null 通过。失败文案为 `必须在指定范围 [a, b]`（`List#toString`）。
pub fn in_enum<T: PartialEq + std::fmt::Display>(
    value: Option<T>,
    allowed: &[T],
) -> Result<(), String> {
    match value {
        Some(value) if !allowed.contains(&value) => {
            let list: Vec<String> = allowed.iter().map(ToString::to_string).collect();
            Err(format!("必须在指定范围 [{}]", list.join(", ")))
        }
        _ => Ok(()),
    }
}

/// yudao `@InEnum(message = "...")`：文案里的 `{value}` 替换为 `[a, b]`。
pub fn in_enum_message<T: PartialEq + std::fmt::Display>(
    value: Option<T>,
    allowed: &[T],
    message: &str,
) -> Result<(), String> {
    in_enum(value, allowed).map_err(|default| {
        let list = default.trim_start_matches("必须在指定范围 ");
        message.replace("{value}", list)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rules() {
        assert!(!not_empty(None));
        assert!(!not_empty(Some("")));
        assert!(length(None, 4, 16));
        assert!(!length(Some("abc"), 4, 16));
        assert!(mobile(Some("15601691300")));
        assert!(!mobile(Some("1560169130")));
        assert!(telephone(Some("010-12345678")));
        assert!(email(Some("a@b.cn")));
        assert!(!email(Some("a@")));
        assert_eq!(
            in_enum(Some(3), &[0, 1]),
            Err("必须在指定范围 [0, 1]".to_owned())
        );
        let mut violations = Violations::new();
        violations
            .check("a", false, "first")
            .check("a", false, "second");
        let errors = violations.finish().unwrap_err();
        let messages: Vec<String> = errors.field_errors()["a"]
            .iter()
            .filter_map(|error| error.message.as_ref().map(ToString::to_string))
            .collect();
        assert_eq!(messages, ["first", "second"]);
    }
}
