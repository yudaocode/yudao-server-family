//! Java `DictTypeServiceImpl`：没有事务和缓存。

use chrono::NaiveDateTime;
use sea_orm::{ActiveValue::Set, ConnectionTrait};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::{Error, Result};

use super::dto::DictTypeSaveReqVo;
use super::repo;
use crate::dict::dict_data;
use crate::entity::dict_type::{self, Column};
use crate::enums::error_code::{
    DICT_TYPE_HAS_CHILDREN, DICT_TYPE_NAME_DUPLICATE, DICT_TYPE_NOT_EXISTS,
    DICT_TYPE_TYPE_DUPLICATE,
};
use crate::support::small_int;

/// Java `LocalDateTimeUtils.EMPTY`：1970-01-01 00:00:00。
fn empty_time() -> NaiveDateTime {
    NaiveDateTime::default()
}

pub(super) async fn create_dict_type<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: DictTypeSaveReqVo,
) -> Result<i64> {
    let name = req.name.unwrap_or_default();
    let kind = req.r#type.unwrap_or_default();
    validate_dict_type_name_unique(db, None, &name).await?;
    validate_dict_type_unique(db, None, &kind).await?;
    let model = dict_type::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        name: Set(name),
        r#type: Set(kind),
        status: Set(small_int(req.status.unwrap_or_default())?),
        remark: Set(req.remark),
        deleted_time: Set(Some(empty_time())),
        ..Default::default()
    };
    Ok(repo::insert(db, model, operator).await?.id)
}

/// 修改 `type` 不级联修改字典数据（与 Java 一致）。
pub(super) async fn update_dict_type<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: DictTypeSaveReqVo,
) -> Result<()> {
    let id = req.id;
    validate_dict_type_exists(db, id).await?;
    let name = req.name.unwrap_or_default();
    let kind = req.r#type.unwrap_or_default();
    validate_dict_type_name_unique(db, id, &name).await?;
    validate_dict_type_unique(db, id, &kind).await?;
    let mut columns = vec![(Column::Name, name.into()), (Column::Type, kind.into())];
    if let Some(status) = req.status {
        columns.push((Column::Status, small_int(status)?.into()));
    }
    if let Some(remark) = req.remark {
        columns.push((Column::Remark, remark.into()));
    }
    repo::update_by_id(db, id.unwrap_or_default(), columns, operator).await?;
    Ok(())
}

pub(super) async fn delete_dict_type<C: ConnectionTrait>(db: &C, id: i64) -> Result<()> {
    let dict_type = validate_dict_type_exists(db, Some(id))
        .await?
        .ok_or_else(|| Error::service(DICT_TYPE_NOT_EXISTS))?;
    if dict_data::repo::count_by_dict_type(db, &dict_type.r#type).await? > 0 {
        return Err(Error::service(DICT_TYPE_HAS_CHILDREN));
    }
    repo::update_to_delete(db, id, yudao_framework::common::util::time::now()).await
}

/// Java `deleteDictTypeList`：先逐个检查有无字典数据，再逐个删除；不存在的编号忽略。
pub(super) async fn delete_dict_type_list<C: ConnectionTrait>(db: &C, ids: &[i64]) -> Result<()> {
    let types = repo::select_by_ids(db, ids).await?;
    for dict_type in &types {
        if dict_data::repo::count_by_dict_type(db, &dict_type.r#type).await? > 0 {
            return Err(Error::service(DICT_TYPE_HAS_CHILDREN));
        }
    }
    let now = yudao_framework::common::util::time::now();
    for dict_type in &types {
        repo::update_to_delete(db, dict_type.id, now).await?;
    }
    Ok(())
}

async fn validate_dict_type_exists<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
) -> Result<Option<dict_type::Model>> {
    let Some(id) = id else {
        return Ok(None);
    };
    match repo::select_by_id(db, id).await? {
        Some(model) => Ok(Some(model)),
        None => Err(Error::service(DICT_TYPE_NOT_EXISTS)),
    }
}

async fn validate_dict_type_name_unique<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    name: &str,
) -> Result<()> {
    match repo::select_by_name(db, name).await? {
        Some(model) if Some(model.id) != id => Err(Error::service(DICT_TYPE_NAME_DUPLICATE)),
        _ => Ok(()),
    }
}

async fn validate_dict_type_unique<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    kind: &str,
) -> Result<()> {
    if kind.is_empty() {
        return Ok(());
    }
    match repo::select_by_type(db, kind).await? {
        Some(model) if Some(model.id) != id => Err(Error::service(DICT_TYPE_TYPE_DUPLICATE)),
        _ => Ok(()),
    }
}

pub(super) async fn get_dict_type<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<dict_type::Model>> {
    repo::select_by_id(db, id).await
}

pub(super) async fn get_dict_type_list<C: ConnectionTrait>(
    db: &C,
) -> Result<Vec<dict_type::Model>> {
    repo::select_list(db).await
}

pub(super) async fn get_dict_type_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    name: Option<&str>,
    kind: Option<&str>,
    status: Option<i32>,
    create_time: [Option<NaiveDateTime>; 2],
) -> Result<PageResult<dict_type::Model>> {
    repo::select_page(db, page, name, kind, status, create_time).await
}
