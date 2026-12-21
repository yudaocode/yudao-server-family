//! Java `Set<Long>` 的成员与遍历顺序。
//!
//! Jackson 把 JSON 数组反序列化为 `HashSet`（默认构造，容量 16），MyBatis 的 `JacksonTypeHandler` 再按遍历顺序写回
//! JSON 列；业务里的 `convertSet`、`CollUtil.subtract` 等同样得到 `HashSet`。成员可以是 `null`（`HashMap` 的 null 键
//! 落在 0 号桶）。这里按 `HashMap` 的桶序还原遍历顺序，供请求绑定、写 JSON 列、读历史数据共用。

use std::fmt;

use serde::de::{Deserialize, Deserializer};
use serde::ser::{Serialize, Serializer};

/// `HashMap` 的初始容量与负载因子：元素数超过 `容量 × 0.75` 时容量翻倍。
const INITIAL_CAPACITY: usize = 16;

/// Java `Set<Long>`（`HashSet`）：去重后的成员，按遍历顺序保存，成员可为 `None`（Java `null`）。
#[derive(Clone, Default, PartialEq, Eq)]
pub struct JavaLongSet(Vec<Option<i64>>);

impl JavaLongSet {
    /// 依次 `add` 后的集合：重复成员只保留第一次，遍历顺序按桶号，同桶按插入先后（Java 8 起扩容拆桶保持桶内相对顺序；
    /// 单桶超过 8 个且容量不小于 64 才树化，编号集合不会出现）。
    pub fn from_members<I: IntoIterator<Item = Option<i64>>>(members: I) -> Self {
        let mut unique: Vec<Option<i64>> = Vec::new();
        for member in members {
            if !unique.contains(&member) {
                unique.push(member);
            }
        }
        let mut capacity = INITIAL_CAPACITY;
        while unique.len() > capacity / 4 * 3 {
            capacity *= 2;
        }
        let mut ordered: Vec<(usize, usize, Option<i64>)> = unique
            .into_iter()
            .enumerate()
            .map(|(index, member)| (bucket(member, capacity), index, member))
            .collect();
        ordered.sort_unstable_by_key(|&(bucket, index, _)| (bucket, index));
        Self(ordered.into_iter().map(|(_, _, member)| member).collect())
    }

    /// 由非空编号构造（业务里计算出的 `Set<Long>`）。
    pub fn from_ids<I: IntoIterator<Item = i64>>(ids: I) -> Self {
        Self::from_members(ids.into_iter().map(Some))
    }

    /// 读 `JacksonTypeHandler` 存的 JSON 列：空串、`null` 为 `None`（Java 字段为 null）；成员可为 `null`。
    /// 非 JSON 数组返回 `Err`（Java 反序列化失败抛异常）。
    pub fn parse_column(text: Option<&str>) -> Result<Option<Self>, serde_json::Error> {
        let Some(text) = text.map(str::trim).filter(|text| !text.is_empty()) else {
            return Ok(None);
        };
        Ok(serde_json::from_str::<Option<Vec<Option<i64>>>>(text)?.map(Self::from_members))
    }

    /// 写 `JacksonTypeHandler` 格式：紧凑 JSON 数组，按遍历顺序，`null` 成员写 `null`（如 `[1,17,3]`、`[null]`）。
    pub fn to_column(&self) -> String {
        serde_json::to_string(&self.0).unwrap_or_else(|_| "[]".to_owned())
    }

    /// 按遍历顺序的全部成员。
    pub fn members(&self) -> &[Option<i64>] {
        &self.0
    }

    /// 按遍历顺序的非空成员。
    pub fn ids(&self) -> Vec<i64> {
        self.0.iter().flatten().copied().collect()
    }

    pub fn contains_null(&self) -> bool {
        self.0.contains(&None)
    }

    pub fn contains(&self, id: i64) -> bool {
        self.0.contains(&Some(id))
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// Java `removeIf(member -> !keep(member))`：按遍历顺序保留满足条件的成员，顺序不变。
    pub fn retain(&mut self, keep: impl FnMut(&Option<i64>) -> bool) {
        self.0.retain(keep);
    }

    /// Hutool `CollUtil.subtract(this, other)` 的遍历顺序：任一为空时返回 `this` 本身；否则克隆 `this` 再
    /// `removeAll(other)`。`HashSet#clone` 经 `HashMap#putMapEntries` 按元素数重新定容量（JDK 17：
    /// `tableSizeFor((int) (size / 0.75f + 1))`），按原遍历顺序逐个放入，所以结果的顺序可能与 `this` 不同。
    pub fn subtract(&self, other: &JavaLongSet) -> Vec<Option<i64>> {
        if self.is_empty() || other.is_empty() {
            return self.0.clone();
        }
        let capacity = clone_capacity(self.0.len());
        let mut ordered: Vec<(usize, usize, Option<i64>)> = self
            .0
            .iter()
            .enumerate()
            .map(|(index, member)| (bucket(*member, capacity), index, *member))
            .collect();
        ordered.sort_unstable_by_key(|&(bucket, index, _)| (bucket, index));
        ordered
            .into_iter()
            .map(|(_, _, member)| member)
            .filter(|member| !other.0.contains(member))
            .collect()
    }
}

/// `HashMap#clone` 的容量（JDK 17 `putMapEntries` 预定容量）：`tableSizeFor((int) (size / 0.75f + 1.0f))`。
fn clone_capacity(size: usize) -> usize {
    #[allow(
        clippy::cast_precision_loss,
        clippy::cast_possible_truncation,
        clippy::cast_sign_loss
    )]
    let wanted = (size as f32 / 0.75_f32 + 1.0_f32) as usize;
    wanted.max(1).next_power_of_two()
}

/// `HashMap#hash` 后的桶号：`Long#hashCode` 为 `(int) (v ^ (v >>> 32))`，再与高 16 位异或；null 键为 0。
fn bucket(member: Option<i64>, capacity: usize) -> usize {
    let hash = match member {
        None => 0,
        Some(value) => {
            let bits = value as u64;
            let h = (bits ^ (bits >> 32)) as u32;
            h ^ (h >> 16)
        }
    };
    hash as usize & (capacity - 1)
}

impl fmt::Debug for JavaLongSet {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_list().entries(&self.0).finish()
    }
}

impl Serialize for JavaLongSet {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.serialize(serializer)
    }
}

impl<'de> Deserialize<'de> for JavaLongSet {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Vec::<Option<i64>>::deserialize(deserializer).map(Self::from_members)
    }
}

impl utoipa::PartialSchema for JavaLongSet {
    fn schema() -> utoipa::openapi::RefOr<utoipa::openapi::schema::Schema> {
        <Vec<Option<i64>> as utoipa::PartialSchema>::schema()
    }
}

impl utoipa::ToSchema for JavaLongSet {}

#[cfg(test)]
mod tests {
    use super::*;

    /// 与 e2e `hash_set_order` 及 Java 实测一致：1 与 17 同桶按插入顺序，null 在 0 号桶。
    #[test]
    fn follows_hash_set_order() {
        assert_eq!(JavaLongSet::from_ids([3, 1, 17]).to_column(), "[1,17,3]");
        assert_eq!(JavaLongSet::from_ids([17, 3, 1]).to_column(), "[17,1,3]");
        assert_eq!(
            JavaLongSet::from_members([Some(5), None, Some(16)]).members(),
            &[None, Some(16), Some(5)]
        );
        assert_eq!(JavaLongSet::from_members([None]).to_column(), "[null]");
        assert_eq!(JavaLongSet::from_ids([2, 2, 1]).ids(), vec![1, 2]);
        // 大编号：高 32 位参与 hash（1L << 32 的 hashCode 为 1）
        assert_eq!(
            JavaLongSet::from_ids([2, 1_i64 << 32]).ids(),
            vec![1_i64 << 32, 2]
        );
        // 负数：-1L 的 hashCode 为 0
        assert_eq!(JavaLongSet::from_ids([1, -1]).ids(), vec![-1, 1]);
    }

    /// 超过 12 个元素扩容到 32：桶号取低 5 位。
    #[test]
    fn resizes_after_threshold() {
        let ids: Vec<i64> = (0..13).map(|i| i * 16).collect();
        // 容量 32 时 0、32、64… 在偶数号桶，16、48… 在 16 号桶之后
        let ordered = JavaLongSet::from_ids(ids.iter().copied()).ids();
        assert_eq!(
            ordered,
            vec![0, 32, 64, 96, 128, 160, 192, 16, 48, 80, 112, 144, 176]
        );
    }

    /// `CollUtil.subtract` 先克隆：2 个元素的克隆容量为 4，3 与 9 换了先后。
    #[test]
    fn subtract_reorders_by_clone_capacity() {
        let set = JavaLongSet::from_ids([3, 9]);
        assert_eq!(set.ids(), vec![3, 9]);
        assert_eq!(
            set.subtract(&JavaLongSet::from_ids([100])),
            vec![Some(9), Some(3)]
        );
        // 另一方为空时返回原集合（不克隆）
        assert_eq!(
            set.subtract(&JavaLongSet::default()),
            vec![Some(3), Some(9)]
        );
        assert_eq!(set.subtract(&JavaLongSet::from_ids([9])), vec![Some(3)]);
        assert_eq!(clone_capacity(1), 2);
        assert_eq!(clone_capacity(11), 16);
        assert_eq!(clone_capacity(12), 32);
    }

    #[test]
    fn column_round_trip() {
        assert_eq!(JavaLongSet::parse_column(None).unwrap(), None);
        assert_eq!(JavaLongSet::parse_column(Some(" ")).unwrap(), None);
        assert_eq!(JavaLongSet::parse_column(Some("null")).unwrap(), None);
        let set = JavaLongSet::parse_column(Some("[139, null]"))
            .unwrap()
            .unwrap();
        assert_eq!(set.members(), &[None, Some(139)]);
        assert!(set.contains_null() && set.contains(139));
        assert!(JavaLongSet::parse_column(Some("x")).is_err());
        let bound: JavaLongSet = serde_json::from_str("[3,1,17,1,null]").unwrap();
        assert_eq!(bound.to_column(), "[null,1,17,3]");
    }
}
