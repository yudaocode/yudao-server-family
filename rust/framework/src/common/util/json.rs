//! JSON 序列化规则，对应 Java `YudaoJacksonAutoConfiguration`。

use serde::{Serialize, Serializer};

/// Java `Long` 的 JSON 表示，对应 Java `NumberSerializer`：
/// 严格落在 `(-9007199254740991, 9007199254740991)` 之间时输出数字，否则（含两个边界值）输出字符串。
///
/// 响应里所有对应 Java `Long` / `long` 的值都用它，包括列表元素和 `CommonResult` 的 `data`。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct JsonLong(pub i64);

impl JsonLong {
    const MAX_SAFE_INTEGER: i64 = 9_007_199_254_740_991;
    const MIN_SAFE_INTEGER: i64 = -9_007_199_254_740_991;
}

impl From<i64> for JsonLong {
    fn from(value: i64) -> Self {
        Self(value)
    }
}

impl Serialize for JsonLong {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        if self.0 > Self::MIN_SAFE_INTEGER && self.0 < Self::MAX_SAFE_INTEGER {
            serializer.serialize_i64(self.0)
        } else {
            serializer.collect_str(&self.0)
        }
    }
}

/// OpenAPI 里按 `int64` 描述（超出安全整数范围时实际输出字符串）。
impl utoipa::PartialSchema for JsonLong {
    fn schema() -> utoipa::openapi::RefOr<utoipa::openapi::schema::Schema> {
        <i64 as utoipa::PartialSchema>::schema()
    }
}

impl utoipa::ToSchema for JsonLong {}

/// Java `Double#toString`：绝对值在 [1e-3, 1e7) 内写十进制（至少一位小数），否则写 `d.dddE±n`。
pub fn java_double(value: f64) -> String {
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0.0".to_owned()
        } else {
            "0.0".to_owned()
        };
    }
    let scientific = format!("{:e}", value.abs());
    let (mantissa, exponent) = scientific.split_once('e').unwrap_or((&scientific, "0"));
    let exponent: i32 = exponent.parse().unwrap_or(0);
    let digits: String = mantissa.chars().filter(|c| *c != '.').collect();
    let sign = if value < 0.0 { "-" } else { "" };
    if !(-3..7).contains(&exponent) {
        let fraction = digits
            .get(1..)
            .filter(|rest| !rest.is_empty())
            .unwrap_or("0");
        return format!("{sign}{}.{fraction}E{exponent}", &digits[..1]);
    }
    if exponent < 0 {
        return format!("{sign}0.{}{digits}", "0".repeat((-exponent - 1) as usize));
    }
    let integer_len = exponent as usize + 1;
    if digits.len() > integer_len {
        format!(
            "{sign}{}.{}",
            &digits[..integer_len],
            &digits[integer_len..]
        )
    } else {
        format!("{sign}{digits}{}.0", "0".repeat(integer_len - digits.len()))
    }
}

#[cfg(test)]
mod tests {
    use super::JsonLong;

    fn to_json(value: i64) -> String {
        serde_json::to_string(&JsonLong(value)).unwrap()
    }

    #[test]
    fn safe_range_is_number() {
        assert_eq!(to_json(0), "0");
        assert_eq!(to_json(9_007_199_254_740_990), "9007199254740990");
        assert_eq!(to_json(-9_007_199_254_740_990), "-9007199254740990");
    }

    #[test]
    fn boundary_and_beyond_is_string() {
        assert_eq!(to_json(9_007_199_254_740_991), "\"9007199254740991\"");
        assert_eq!(to_json(-9_007_199_254_740_991), "\"-9007199254740991\"");
        assert_eq!(to_json(i64::MAX), "\"9223372036854775807\"");
        assert_eq!(to_json(i64::MIN), "\"-9223372036854775808\"");
    }

    #[test]
    fn none_is_null() {
        assert_eq!(serde_json::to_string(&None::<JsonLong>).unwrap(), "null");
    }
}
