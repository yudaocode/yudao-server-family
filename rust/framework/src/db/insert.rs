//! 插入的统一入口。MySQL 由自增列生成主键；PostgreSQL 的表没有自增默认值，先取 `<表名>_seq`
//! 的下一个值写入主键，对应 Java 实体的 `@KeySequence("<表名>_seq")` 与 MyBatis-Plus
//! `PostgreKeyGenerator`。业务代码不直接写 `nextval`，也不给表加默认值。Java 实体的序列名不是
//! `<表名>_seq` 时（9be291b8 只有 `OAuth2RefreshTokenDO` 用 `system_oauth2_access_token_seq`）用
//! [`insert_with_sequence`] 显式给出。
//!
//! 工作区的 `clippy.toml` 禁止在别处直接调用 sea-orm 的 `insert`/`insert_many`，只有这里放行。
#![allow(clippy::disallowed_methods)]

use sea_orm::sea_query::{ColumnType, IntoCondition, IntoValueTuple, ValueTuple};
use sea_orm::{
    ActiveModelTrait, ActiveValue, ColumnTrait, ConnectionTrait, DbBackend, EntityName,
    EntityTrait, Insert, InsertMany, IntoActiveModel, Iterable, PrimaryKeyToColumn,
    PrimaryKeyTrait, QueryFilter, Statement, Value,
};

use crate::common::exception::{Error, Result};

/// 插入一行：PostgreSQL 下先补主键。返回的 [`Insert`] 再按需 `exec`/`exec_with_returning`。
pub async fn insert<A, C>(db: &C, model: A) -> Result<Insert<A>>
where
    A: ActiveModelTrait,
    C: ConnectionTrait,
{
    let mut models = vec![model];
    assign_ids(db, &mut models, None).await?;
    let model = models.pop().expect("一行");
    Ok(<A::Entity as EntityTrait>::insert(model))
}

/// 同 [`insert`]，PostgreSQL 下从指定的序列取主键，对应 Java `@KeySequence` 写的序列名与表名不一致的实体。
pub async fn insert_with_sequence<A, C>(db: &C, model: A, sequence: &str) -> Result<Insert<A>>
where
    A: ActiveModelTrait,
    C: ConnectionTrait,
{
    let mut models = vec![model];
    assign_ids(db, &mut models, Some(sequence)).await?;
    let model = models.pop().expect("一行");
    Ok(<A::Entity as EntityTrait>::insert(model))
}

/// 批量插入：PostgreSQL 下一次取够主键。
pub async fn insert_many<A, C>(db: &C, models: impl IntoIterator<Item = A>) -> Result<InsertMany<A>>
where
    A: ActiveModelTrait,
    C: ConnectionTrait,
{
    let mut models: Vec<A> = models.into_iter().collect();
    assign_ids(db, &mut models, None).await?;
    Ok(<A::Entity as EntityTrait>::insert_many(models))
}

/// 插入并读回整行。MySQL 按写入的主键回查，PostgreSQL 沿用 RETURNING。
pub async fn insert_returning<A, C>(
    db: &C,
    model: A,
    scope: impl IntoCondition,
) -> Result<<A::Entity as EntityTrait>::Model>
where
    A: ActiveModelTrait,
    A::Entity: EntityTrait<PrimaryKey: PrimaryKeyTrait<ValueType = i64>>,
    <A::Entity as EntityTrait>::Model: IntoActiveModel<A>,
    C: ConnectionTrait,
{
    if db.get_database_backend() == DbBackend::MySql {
        let id = insert_get_id(db, model).await?;
        return A::Entity::find_by_id(id)
            .filter(scope)
            .one(db)
            .await?
            .ok_or_else(|| Error::internal("找不到刚插入的记录"));
    }
    Ok(insert(db, model).await?.exec_with_returning(db).await?)
}

/// 插入一行并返回主键，不读回整行。主键列不是有符号 `bigint` 的表（PostgreSQL 脚本里
/// `system_social_user` 等为 `numeric(20,0)`，对应 MySQL `BIGINT UNSIGNED`）用它：PostgreSQL 下
/// 用预先取到的序列值，不经 `RETURNING` 把 numeric 解码成 `i64`。
pub async fn insert_get_id<A, C>(db: &C, model: A) -> Result<i64>
where
    A: ActiveModelTrait,
    C: ConnectionTrait,
{
    let mut models = vec![model];
    assign_ids(db, &mut models, None).await?;
    let model = models.pop().expect("一行");
    // OceanBase 显式写入自增列时返回的 last_insert_id 为 0，SeaORM 的 exec 会误报未插入。
    // 与已分配的 PostgreSQL 序列一样，按实际写入的主键回填，仍由数据库检查冲突。
    if let Some(key) = model.get_primary_key_value() {
        let id = decode_id(key)?;
        <A::Entity as EntityTrait>::insert(model)
            .exec_without_returning(db)
            .await?;
        return written_id(db.get_database_backend(), id);
    }
    let result = <A::Entity as EntityTrait>::insert(model).exec(db).await?;
    decode_id(result.last_insert_id.into_value_tuple())
}

// Connector/J 把 MySQL 生成键作为无符号数回填。负数越界在 INSERT 成功之后报错，
// 让调用方原有的事务决定是否回滚（定时任务等回滚，部门等自动提交的保留行）。
fn written_id(backend: DbBackend, id: i64) -> Result<i64> {
    if backend == DbBackend::MySql && id < 0 {
        return Err(Error::internal(format!(
            "生成键 {} 超出 Long 范围",
            id as u64
        )));
    }
    Ok(id)
}

fn decode_id(value: ValueTuple) -> Result<i64> {
    match value {
        ValueTuple::One(Value::BigInt(Some(id))) => Ok(id),
        ValueTuple::One(Value::Int(Some(id))) => Ok(i64::from(id)),
        other => Err(Error::internal(format!("无法识别的主键：{other:?}"))),
    }
}

/// 创建请求带来的主键，对应 Java `BeanUtils.toBean` 把请求的 `id` 同名复制进实体后单条 `insert`：
/// - MySQL（`IdType.AUTO`）：非空时照写主键列，主键冲突按系统异常；为空由自增列生成。0 同样交给
///   自增列（MySQL 默认对 0 自增，Java 再由 `Jdbc3KeyGenerator` 回填生成值），这里按未设置处理。
/// - PostgreSQL（`IdType.INPUT` 加 `@KeySequence`）：MyBatis 的 `SelectKeyGenerator` 在插入前无条件用
///   `<表名>_seq` 的下一个值覆盖主键，请求里的值不生效；这里返回未设置，由 [`insert`] 取序列。
pub fn request_id(backend: DbBackend, id: Option<i64>) -> ActiveValue<i64> {
    match id {
        Some(id) if id != 0 && backend != DbBackend::Postgres => ActiveValue::Set(id),
        _ => ActiveValue::NotSet,
    }
}

/// PostgreSQL 下给未设置主键的行取序列（`sequence`，默认 `<表名>_seq`）的下一个值；已显式设置主键的行不变。
async fn assign_ids<A, C>(db: &C, models: &mut [A], sequence: Option<&str>) -> Result<()>
where
    A: ActiveModelTrait,
    C: ConnectionTrait,
{
    if db.get_database_backend() != DbBackend::Postgres {
        return Ok(());
    }
    let column = single_primary_key::<A::Entity>()?;
    let pending: Vec<usize> = models
        .iter()
        .enumerate()
        .filter(|(_, model)| model.get(column).is_not_set())
        .map(|(index, _)| index)
        .collect();
    if pending.is_empty() {
        return Ok(());
    }
    let sequence = match sequence {
        Some(sequence) => sequence.to_owned(),
        None => format!("{}_seq", <A::Entity as Default>::default().table_name()),
    };
    // openGauss 的 nextval 返回 numeric，统一按有符号 64 位整数解码。
    let rows = db
        .query_all_raw(Statement::from_sql_and_values(
            DbBackend::Postgres,
            "SELECT CAST(nextval($1::regclass) AS BIGINT) AS id FROM generate_series(1, $2)",
            [
                Value::from(sequence.as_str()),
                Value::from(pending.len() as i64),
            ],
        ))
        .await?;
    if rows.len() != pending.len() {
        return Err(Error::internal(format!("{sequence} 取到的主键数量不对")));
    }
    let big = matches!(
        column.def().get_column_type(),
        ColumnType::BigInteger | ColumnType::BigUnsigned
    );
    for (index, row) in pending.into_iter().zip(rows) {
        let id: i64 = row.try_get("", "id")?;
        let value = if big {
            Value::from(id)
        } else {
            Value::from(
                i32::try_from(id)
                    .map_err(|_| Error::internal(format!("{sequence} 的值超出主键类型")))?,
            )
        };
        models[index].set(column, value);
    }
    Ok(())
}

fn single_primary_key<E: EntityTrait>() -> Result<E::Column> {
    let mut keys = E::PrimaryKey::iter();
    match (keys.next(), keys.next()) {
        (Some(key), None) => Ok(key.into_column()),
        _ => Err(Error::internal(format!(
            "{} 不是单列主键，不能按序列生成",
            E::default().table_name()
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn request_key_is_only_assigned_for_nonzero_mysql_ids() {
        for id in [None, Some(0), Some(42), Some(-7)] {
            let mysql = request_id(DbBackend::MySql, id)
                .into_value()
                .map(|value| decode_id(value.into_value_tuple()).unwrap());
            assert_eq!(mysql, id.filter(|value| *value != 0));
            assert!(request_id(DbBackend::Postgres, id).is_not_set());
        }
    }

    #[test]
    fn mysql_negative_generated_key_overflows_after_write() {
        assert!(written_id(DbBackend::MySql, -7).is_err());
        assert_eq!(written_id(DbBackend::MySql, 42).unwrap(), 42);
        assert_eq!(written_id(DbBackend::Postgres, -7).unwrap(), -7);
    }

    #[test]
    fn decode_id_accepts_both_integer_widths() {
        assert_eq!(
            decode_id(i32::MAX.into_value_tuple()).unwrap(),
            i64::from(i32::MAX)
        );
        assert_eq!(decode_id(i64::MAX.into_value_tuple()).unwrap(), i64::MAX);
        assert!(decode_id((1_i64, 2_i64).into_value_tuple()).is_err());
    }
}
