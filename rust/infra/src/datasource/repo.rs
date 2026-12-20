//! 数据源配置的查询（未删除的记录）。

use sea_orm::{ColumnTrait, DatabaseConnection, EntityTrait, QueryFilter};
use yudao_framework::Result;
use yudao_framework::db::not_deleted;

use crate::entity::data_source_config::{Column, Entity, Model};

pub(super) fn configs() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

pub(super) async fn select_by_id(db: &DatabaseConnection, id: i64) -> Result<Option<Model>> {
    Ok(configs().filter(Column::Id.eq(id)).one(db).await?)
}
