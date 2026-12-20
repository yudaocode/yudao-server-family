//! 编号列表进 `IN (...)` 条件前的处理，对应 MyBatis-Plus 对 `List<Long>`（成员可为 `null`）的拼接结果。

use crate::common::exception::{Error, Result};

/// `selectByIds(ids)` 与 Wrapper 的 `in(column, ids)`：列表为空时 MyBatis 拼出 `IN ()`，数据库报语法错误，
/// Java 按系统异常返回；否则返回非空成员（`IN (1, null)` 里的 `null` 匹配不到行）。
pub fn select_ids(ids: &[Option<i64>]) -> Result<Vec<i64>> {
    if ids.is_empty() {
        return Err(Error::internal(
            "SQL syntax error: empty IN () from selectByIds/in with an empty collection",
        ));
    }
    Ok(present_ids(ids))
}

/// `deleteByIds(ids)` 等允许空列表的批量操作：空列表直接返回（不执行 SQL），`null` 成员匹配不到行。
pub fn present_ids(ids: &[Option<i64>]) -> Vec<i64> {
    ids.iter().flatten().copied().collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_select_is_system_error() {
        assert!(matches!(select_ids(&[]), Err(Error::Internal(_))));
        assert_eq!(select_ids(&[None, None]).unwrap(), Vec::<i64>::new());
        assert_eq!(select_ids(&[Some(1), None, Some(2)]).unwrap(), vec![1, 2]);
        assert_eq!(present_ids(&[]), Vec::<i64>::new());
        assert_eq!(present_ids(&[None, Some(3)]), vec![3]);
    }
}
