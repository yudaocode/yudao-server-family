//! `system_dict_data` 的读写。在忽略租户清单里（`DictDataDO` 标注 `@TenantIgnore`，表没有 `tenant_id`）。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, PaginatorTrait, QueryFilter,
    QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::web::paginate;

use crate::entity::dict_data::{ActiveModel, Column, Entity, Model};

fn alive() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

pub(crate) async fn select_by_id<C: ConnectionTrait>(db: &C, id: i64) -> Result<Option<Model>> {
    Ok(alive().filter(Column::Id.eq(id)).one(db).await?)
}

pub(crate) async fn select_by_dict_type_and_value<C: ConnectionTrait>(
    db: &C,
    dict_type: &str,
    value: &str,
) -> Result<Option<Model>> {
    select_one(
        alive()
            .filter(Column::DictType.eq(dict_type))
            .filter(Column::Value.eq(value)),
        db,
    )
    .await
}

pub(crate) async fn count_by_dict_type<C: ConnectionTrait>(db: &C, dict_type: &str) -> Result<u64> {
    Ok(alive()
        .filter(Column::DictType.eq(dict_type))
        .count(db)
        .await?)
}

pub(super) async fn select_list_by_status_and_dict_type<C: ConnectionTrait>(
    db: &C,
    status: i16,
    dict_type: Option<&str>,
) -> Result<Vec<Model>> {
    let mut select = alive().filter(Column::Status.eq(status));
    if let Some(dict_type) = dict_type.filter(|value| !value.is_empty()) {
        select = select.filter(Column::DictType.eq(dict_type));
    }
    Ok(select.all(db).await?)
}

/// Java `getDictDataListByDictType`：含停用项，按排序升序（同排序按编号）。
pub(crate) async fn select_list_by_dict_types<C: ConnectionTrait>(
    db: &C,
    dict_types: &[&str],
) -> Result<Vec<Model>> {
    if dict_types.is_empty() {
        return Ok(Vec::new());
    }
    Ok(alive()
        .filter(Column::DictType.is_in(dict_types.iter().copied()))
        .order_by_asc(Column::Sort)
        .order_by_asc(Column::Id)
        .all(db)
        .await?)
}

/// Java `DictDataMapper#selectPage`：`label LIKE`、`dict_type =`、`status =`，`ORDER BY dict_type DESC, sort DESC`。
pub(crate) async fn select_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    label: Option<&str>,
    dict_type: Option<&str>,
    status: Option<i32>,
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(label) = label.filter(|value| has_text(value)) {
        select = select.filter(Column::Label.contains(label));
    }
    if let Some(dict_type) = dict_type.filter(|value| !value.is_empty()) {
        select = select.filter(Column::DictType.eq(dict_type));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    paginate(
        select
            .order_by_desc(Column::DictType)
            .order_by_desc(Column::Sort),
        db,
        page,
    )
    .await
}

pub(crate) async fn insert<C: ConnectionTrait>(
    db: &C,
    mut model: ActiveModel,
    operator: Option<String>,
) -> Result<Model> {
    let now = yudao_framework::common::util::time::now();
    model.creator = Set(operator.clone());
    model.updater = Set(operator);
    model.create_time = Set(now);
    model.update_time = Set(now);
    yudao_framework::db::insert_returning(db, model, not_deleted(Entity)).await
}

pub(crate) async fn update_by_id<C: ConnectionTrait>(
    db: &C,
    id: i64,
    columns: Vec<(Column, sea_orm::Value)>,
    operator: Option<String>,
) -> Result<u64> {
    let mut update = Entity::update_many()
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    for (column, value) in columns {
        update = update.col_expr(column, Expr::value(value));
    }
    Ok(update
        .filter(Column::Id.eq(id))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?
        .rows_affected)
}

pub(crate) async fn delete_by_ids<C: ConnectionTrait>(
    db: &C,
    ids: &[i64],
    operator: Option<String>,
) -> Result<u64> {
    if ids.is_empty() {
        return Ok(0);
    }
    Ok(mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?
        .rows_affected)
}
