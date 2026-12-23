use std::collections::HashMap;

use axum::Router;
use axum::extract::State;
use axum::routing::get;
use yudao_framework::Result;
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller};
use yudao_framework::web::RequestParams;

use super::dto::{LoginLogRespVo, OperateLogRespVo};
use super::login_log::{self, LoginLogPageReq};
use super::operate_log::{self, OperateLogPageReq};
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::entity::login_log::Model as LoginLog;
use crate::entity::operate_log::Model as OperateLog;
use crate::enums::dict_types;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/system/operate-log/page", get(get_operate_log_page))
            .route("/system/operate-log/get", get(get_operate_log))
            .route("/system/login-log/page", get(get_login_log_page))
            .route("/system/login-log/get", get(get_login_log))
            .route(
                "/system/operate-log/export-excel",
                with_operate_type(get(export_operate_log), operate_type::EXPORT),
            )
            .route(
                "/system/login-log/export-excel",
                with_operate_type(get(export_login_log), operate_type::EXPORT),
            ),
    )
}

/// easy-trans 翻译 `userName`：按编号取租户内用户昵称（翻译时数据权限不生效）。
async fn with_user_names(
    ctx: &Ctx,
    caller: &Caller,
    logs: Vec<OperateLog>,
) -> Result<Vec<OperateLogRespVo>> {
    let ids: Vec<i64> = logs.iter().map(|log| log.user_id).collect();
    let names: HashMap<i64, String> =
        crate::user::repo::select_nicknames(&ctx.db, &caller.tenant, &ids).await?;
    Ok(logs
        .into_iter()
        .map(|log| {
            let name = names.get(&log.user_id).cloned();
            OperateLogRespVo::new(log, name)
        })
        .collect())
}

#[utoipa::path(
    get,
    path = "/admin-api/system/operate-log/page",
    tag = "管理后台 - 操作日志",
    summary = "查看操作日志分页列表",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("bizId" = Option<i64>, Query),
        ("type" = Option<String>, Query),
        ("subType" = Option<String>, Query),
        ("action" = Option<String>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<OperateLogRespVo>>))
)]
async fn get_operate_log_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<OperateLogRespVo>>> {
    let result = query_operate_log_page(
        &ctx,
        &caller,
        &params,
        &auth,
        "system:operate-log:query",
        false,
    )
    .await?;
    let total = result.total;
    let list = with_user_names(&ctx, &caller, result.list).await?;
    Ok(CommonResult::success(Some(PageResult { total, list })))
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_operate_log_page(
    ctx: &Ctx,
    caller: &Caller,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<OperateLog>> {
    let mut page = params.page_param()?;
    let req = OperateLogPageReq {
        user_id: params.prop_i64("userId")?,
        biz_id: params.prop_i64("bizId")?,
        log_type: params.prop_string("type"),
        sub_type: params.prop_string("subType"),
        action: params.prop_string("action"),
        create_time: params.prop_datetime_range("createTime")?,
    };
    if export {
        page = page.without_paging();
    }
    auth.has_permission(permission_code).await?;
    operate_log::get_operate_log_page(&ctx.db, &caller.tenant, page, req).await
}

/// 「用户类型」只有 `@DictFormat`、没有 `DictConvert`，Java 输出原始数值。
#[utoipa::path(
    get,
    path = "/admin-api/system/operate-log/export-excel",
    tag = "管理后台 - 操作日志",
    summary = "导出操作日志",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("bizId" = Option<i64>, Query),
        ("type" = Option<String>, Query),
        ("subType" = Option<String>, Query),
        ("action" = Option<String>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_operate_log(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_operate_log_page(
        &ctx,
        &caller,
        &params,
        &auth,
        "system:operate-log:export",
        true,
    )
    .await?
    .list;
    let ids: Vec<i64> = list.iter().map(|log| log.user_id).collect();
    let names: HashMap<i64, String> =
        crate::user::repo::select_nicknames(&ctx.db, &caller.tenant, &ids).await?;
    let mut sheet = ExcelSheet::new(
        "数据列表",
        &[
            "日志编号",
            "操作人",
            "用户类型",
            "操作模块类型",
            "操作名",
            "操作模块业务编号",
        ],
    );
    for log in list {
        sheet.push(excel_row![
            log.id,
            names.get(&log.user_id).cloned(),
            log.user_type,
            log.r#type,
            log.sub_type,
            log.biz_id,
        ]);
    }
    ExcelFile::write("操作日志.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/system/operate-log/get", tag = "管理后台 - 操作日志", summary = "查看操作日志", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<OperateLogRespVo>)))]
async fn get_operate_log(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<OperateLogRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:operate-log:query").await?;
    // 详情只做 BeanUtils 转换，只有分页接口标了 @TransMethodResult。
    let log = operate_log::get_operate_log(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(
        log.map(|log| OperateLogRespVo::new(log, None)),
    ))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/login-log/page",
    tag = "管理后台 - 登录日志",
    summary = "获得登录日志分页列表",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userIp" = Option<String>, Query),
        ("username" = Option<String>, Query),
        ("status" = Option<bool>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<LoginLogRespVo>>))
)]
async fn get_login_log_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<LoginLogRespVo>>> {
    let result = query_login_log_page(
        &ctx,
        &caller,
        &params,
        &auth,
        "system:login-log:query",
        false,
    )
    .await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_login_log_page(
    ctx: &Ctx,
    caller: &Caller,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<LoginLog>> {
    let mut page = params.page_param()?;
    let req = LoginLogPageReq {
        user_ip: params.prop_string("userIp"),
        username: params.prop_string("username"),
        status: params.prop_bool("status")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    if export {
        page = page.without_paging();
    }
    auth.has_permission(permission_code).await?;
    login_log::get_login_log_page(&ctx.db, &caller.tenant, page, req).await
}

#[utoipa::path(
    get,
    path = "/admin-api/system/login-log/export-excel",
    tag = "管理后台 - 登录日志",
    summary = "导出登录日志 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userIp" = Option<String>, Query),
        ("username" = Option<String>, Query),
        ("status" = Option<bool>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_login_log(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_login_log_page(
        &ctx,
        &caller,
        &params,
        &auth,
        "system:login-log:export",
        true,
    )
    .await?
    .list;
    let dict =
        load_dict_table(&ctx.db, &[dict_types::LOGIN_TYPE, dict_types::LOGIN_RESULT]).await?;
    let mut sheet = ExcelSheet::new(
        "数据列表",
        &[
            "日志主键",
            "日志类型",
            "用户账号",
            "登录结果",
            "登录 IP",
            "浏览器 UA",
            "登录时间",
        ],
    );
    for log in list {
        sheet.push(excel_row![
            log.id,
            dict.cell(dict_types::LOGIN_TYPE, Some(log.log_type)),
            log.username,
            dict.cell(dict_types::LOGIN_RESULT, Some(log.result)),
            log.user_ip,
            log.user_agent,
            log.create_time,
        ]);
    }
    ExcelFile::write("登录日志.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/system/login-log/get", tag = "管理后台 - 登录日志", summary = "获得登录日志", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<LoginLogRespVo>)))]
async fn get_login_log(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<LoginLogRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:login-log:query").await?;
    let log = login_log::get_login_log(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(log.map(Into::into)))
}
