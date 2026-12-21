//! Java `PostServiceImpl`：没有事务、缓存和操作日志。

use sea_orm::{ActiveValue, ConnectionTrait};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use super::dto::PostSaveReqVo;
use super::repo;
use crate::entity::post::{self, Column};
use crate::enums::error_code::{
    POST_CODE_DUPLICATE, POST_NAME_DUPLICATE, POST_NOT_ENABLE, POST_NOT_FOUND,
};

pub(super) async fn create_post<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    req: PostSaveReqVo,
) -> Result<i64> {
    validate_post_for_create_or_update(db, tenant, None, &req).await?;
    let model = post::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        name: ActiveValue::Set(req.name.unwrap_or_default()),
        code: ActiveValue::Set(req.code.unwrap_or_default()),
        sort: ActiveValue::Set(req.sort.unwrap_or_default()),
        status: req.status.map_or(ActiveValue::NotSet, |status| {
            ActiveValue::Set(status as i16)
        }),
        remark: ActiveValue::Set(req.remark),
        ..Default::default()
    };
    Ok(repo::insert(db, tenant, model, operator).await?.id)
}

pub(super) async fn update_post<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    req: PostSaveReqVo,
) -> Result<()> {
    validate_post_for_create_or_update(db, tenant, req.id, &req).await?;
    // Java 不校验编号必填：为空时跳过存在校验，名称、编码仍按新增查重，`updateById` 不命中任何行，照常成功
    let Some(id) = req.id else {
        return Ok(());
    };
    let mut columns = Vec::new();
    if let Some(name) = req.name {
        columns.push((Column::Name, name.into()));
    }
    if let Some(code) = req.code {
        columns.push((Column::Code, code.into()));
    }
    if let Some(sort) = req.sort {
        columns.push((Column::Sort, sort.into()));
    }
    if let Some(status) = req.status {
        columns.push((Column::Status, (status as i16).into()));
    }
    if let Some(remark) = req.remark {
        columns.push((Column::Remark, remark.into()));
    }
    repo::update_by_id(db, tenant, id, columns, operator).await?;
    Ok(())
}

pub(super) async fn delete_post<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
    operator: Option<String>,
) -> Result<()> {
    validate_post_exists(db, tenant, Some(id)).await?;
    repo::delete_by_ids(db, tenant, &[id], operator).await?;
    Ok(())
}

/// Java `deletePostList`：不校验，直接删除。
pub(super) async fn delete_post_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
    operator: Option<String>,
) -> Result<()> {
    repo::delete_by_ids(db, tenant, ids, operator).await?;
    Ok(())
}

async fn validate_post_for_create_or_update<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: Option<i64>,
    req: &PostSaveReqVo,
) -> Result<()> {
    validate_post_exists(db, tenant, id).await?;
    if let Some(post) =
        repo::select_by_name(db, tenant, req.name.as_deref().unwrap_or_default()).await?
        && Some(post.id) != id
    {
        return Err(Error::service(POST_NAME_DUPLICATE));
    }
    if let Some(post) =
        repo::select_by_code(db, tenant, req.code.as_deref().unwrap_or_default()).await?
        && Some(post.id) != id
    {
        return Err(Error::service(POST_CODE_DUPLICATE));
    }
    Ok(())
}

async fn validate_post_exists<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: Option<i64>,
) -> Result<()> {
    let Some(id) = id else {
        return Ok(());
    };
    match repo::select_by_id(db, tenant, id).await? {
        Some(_) => Ok(()),
        None => Err(Error::service(POST_NOT_FOUND)),
    }
}

pub(super) async fn get_post<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<post::Model>> {
    repo::select_by_id(db, tenant, id).await
}

pub(super) async fn get_post_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    code: Option<&str>,
    name: Option<&str>,
    status: Option<i32>,
) -> Result<PageResult<post::Model>> {
    repo::select_page(db, tenant, page, code, name, status).await
}

/// Java `getPostList(null, [ENABLE])` 后按 `sort` 升序（稳定）。
pub(super) async fn get_enable_post_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
) -> Result<Vec<post::Model>> {
    let mut list = repo::select_list_by_status(db, tenant, &[common_status::ENABLE]).await?;
    list.sort_by_key(|post| post.sort);
    Ok(list)
}

/// Java `getPostList(ids)`。
pub(crate) async fn get_post_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
) -> Result<Vec<post::Model>> {
    repo::select_by_ids(db, tenant, ids).await
}

/// Java `validatePostList(ids)`：按集合的遍历顺序逐个检查存在且启用；`null` 成员查不到，报岗位不存在。
pub(crate) async fn validate_post_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[Option<i64>],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    let present: Vec<i64> = ids.iter().flatten().copied().collect();
    let posts = repo::select_by_ids(db, tenant, &present).await?;
    for id in ids {
        let post = posts
            .iter()
            .find(|post| Some(post.id) == *id)
            .ok_or_else(|| Error::service(POST_NOT_FOUND))?;
        if post.status != common_status::ENABLE {
            return Err(Error::service_args(POST_NOT_ENABLE, &[&post.name]));
        }
    }
    Ok(())
}
