//! Java `DictDataServiceImpl`：没有事务和缓存。

use sea_orm::{ActiveValue::Set, ConnectionTrait};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::{Error, Result};

use super::dto::DictDataSaveReqVo;
use super::repo;
use crate::dict::dict_type;
use crate::entity::dict_data::{self, Column};
use crate::enums::error_code::{
    DICT_DATA_NOT_EXISTS, DICT_DATA_VALUE_DUPLICATE, DICT_TYPE_NOT_ENABLE, DICT_TYPE_NOT_EXISTS,
};

pub(super) async fn create_dict_data<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: DictDataSaveReqVo,
) -> Result<i64> {
    let dict_type = req.dict_type.clone().unwrap_or_default();
    let value = req.value.clone().unwrap_or_default();
    validate_dict_type_exists(db, &dict_type).await?;
    validate_dict_data_value_unique(db, None, &dict_type, &value).await?;
    let model = dict_data::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        sort: Set(req.sort.unwrap_or_default()),
        label: Set(req.label.unwrap_or_default()),
        value: Set(value),
        dict_type: Set(dict_type),
        status: Set(req.status.unwrap_or_default() as i16),
        color_type: req
            .color_type
            .map_or(sea_orm::ActiveValue::NotSet, |v| Set(Some(v))),
        css_class: req
            .css_class
            .map_or(sea_orm::ActiveValue::NotSet, |v| Set(Some(v))),
        remark: Set(req.remark),
        ..Default::default()
    };
    Ok(repo::insert(db, model, operator).await?.id)
}

pub(super) async fn update_dict_data<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: DictDataSaveReqVo,
) -> Result<()> {
    let id = req.id;
    if let Some(id) = id
        && repo::select_by_id(db, id).await?.is_none()
    {
        return Err(Error::service(DICT_DATA_NOT_EXISTS));
    }
    let dict_type = req.dict_type.unwrap_or_default();
    let value = req.value.unwrap_or_default();
    validate_dict_type_exists(db, &dict_type).await?;
    validate_dict_data_value_unique(db, id, &dict_type, &value).await?;
    let mut columns = vec![
        (Column::Label, req.label.unwrap_or_default().into()),
        (Column::Value, value.into()),
        (Column::DictType, dict_type.into()),
        (Column::CssClass, req.css_class.into()),
    ];
    if let Some(sort) = req.sort {
        columns.push((Column::Sort, sort.into()));
    }
    if let Some(status) = req.status {
        columns.push((Column::Status, (status as i16).into()));
    }
    if let Some(color_type) = req.color_type {
        columns.push((Column::ColorType, color_type.into()));
    }
    if let Some(remark) = req.remark {
        columns.push((Column::Remark, remark.into()));
    }
    repo::update_by_id(db, id.unwrap_or_default(), columns, operator).await?;
    Ok(())
}

pub(super) async fn delete_dict_data<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    if repo::select_by_id(db, id).await?.is_none() {
        return Err(Error::service(DICT_DATA_NOT_EXISTS));
    }
    repo::delete_by_ids(db, &[id], operator).await?;
    Ok(())
}

pub(super) async fn delete_dict_data_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    repo::delete_by_ids(db, ids, operator).await?;
    Ok(())
}

async fn validate_dict_type_exists<C: ConnectionTrait>(db: &C, kind: &str) -> Result<()> {
    let dict_type = dict_type::repo::select_by_type(db, kind)
        .await?
        .ok_or_else(|| Error::service(DICT_TYPE_NOT_EXISTS))?;
    if dict_type.status != common_status::ENABLE {
        return Err(Error::service(DICT_TYPE_NOT_ENABLE));
    }
    Ok(())
}

async fn validate_dict_data_value_unique<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    dict_type: &str,
    value: &str,
) -> Result<()> {
    match repo::select_by_dict_type_and_value(db, dict_type, value).await? {
        Some(model) if Some(model.id) != id => Err(Error::service(DICT_DATA_VALUE_DUPLICATE)),
        _ => Ok(()),
    }
}

pub(super) async fn get_dict_data<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<dict_data::Model>> {
    repo::select_by_id(db, id).await
}

/// Java `getDictDataList(ENABLE, dictType)`：按 `dictType`、`sort` 升序。
pub(super) async fn get_enable_dict_data_list<C: ConnectionTrait>(
    db: &C,
    dict_type: Option<&str>,
) -> Result<Vec<dict_data::Model>> {
    let mut list =
        repo::select_list_by_status_and_dict_type(db, common_status::ENABLE, dict_type).await?;
    list.sort_by(|left, right| {
        left.dict_type
            .encode_utf16()
            .cmp(right.dict_type.encode_utf16())
            .then(left.sort.cmp(&right.sort))
    });
    Ok(list)
}

pub(super) async fn get_dict_data_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    label: Option<&str>,
    dict_type: Option<&str>,
    status: Option<i32>,
) -> Result<PageResult<dict_data::Model>> {
    repo::select_page(db, page, label, dict_type, status).await
}

/// Java `DictFrameworkUtils.parseDictDataLabel`：查不到时为空串（用于操作日志的性别等字段）。
pub(crate) async fn parse_dict_data_label<C: ConnectionTrait>(
    db: &C,
    dict_type: &str,
    value: &str,
) -> Result<String> {
    Ok(repo::select_by_dict_type_and_value(db, dict_type, value)
        .await?
        .map(|data| data.label)
        .unwrap_or_default())
}
