use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{JobLogRespVo, JobRespVo, JobSaveReqVo};
use super::service::{self, JobLogPageQuery};
use crate::InfraCtx;
use crate::enums::dict_types;

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/infra/job/create",
                post(permission(create_job, "infra:job:create")),
            )
            .route(
                "/infra/job/update",
                put(permission(update_job, "infra:job:update")),
            )
            .route("/infra/job/update-status", put(update_job_status))
            .route("/infra/job/delete", delete(delete_job))
            .route("/infra/job/delete-list", delete(delete_job_list))
            .route("/infra/job/trigger", put(trigger_job))
            .route(
                "/infra/job/sync",
                post(permission(sync_job, "infra:job:create")),
            )
            .route("/infra/job/get", get(get_job))
            .route("/infra/job/page", get(get_job_page))
            .route("/infra/job/get_next_times", get(get_job_next_times))
            .route("/infra/job-log/get", get(get_job_log))
            .route("/infra/job-log/page", get(get_job_log_page))
            .route(
                "/infra/job/export-excel",
                with_operate_type(get(export_job), operate_type::EXPORT),
            )
            // Java 任务日志导出复用 `infra:job:export`
            .route(
                "/infra/job-log/export-excel",
                with_operate_type(get(export_job_log), operate_type::EXPORT),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/infra/job/create", tag = "管理后台 - 定时任务", summary = "创建定时任务", request_body = JobSaveReqVo)]
async fn create_job(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<JobSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let operator = caller.operator();
    let id =
        detached(async move { service::create_job(&ctx.db, &ctx.scheduler, operator, req).await })
            .await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/infra/job/update", tag = "管理后台 - 定时任务", summary = "更新定时任务", request_body = JobSaveReqVo)]
async fn update_job(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<JobSaveReqVo>,
) -> Result<CommonResult<bool>> {
    let operator = caller.operator();
    detached(async move { service::update_job(&ctx.db, &ctx.scheduler, operator, req).await })
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(put, path = "/admin-api/infra/job/update-status", tag = "管理后台 - 定时任务", summary = "更新定时任务的状态", params(("id" = i64, Query), ("status" = i32, Query)))]
async fn update_job_status(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    let status = i32::try_from(params.required_long("status")?).unwrap_or(i32::MIN);
    auth.has_permission("infra:job:update").await?;
    let operator = caller.operator();
    detached(async move {
        service::update_job_status(&ctx.db, &ctx.scheduler, operator, id, status).await
    })
    .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/job/delete", tag = "管理后台 - 定时任务", summary = "删除定时任务", params(("id" = i64, Query)))]
async fn delete_job(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:job:delete").await?;
    let operator = auth.operator();
    detached(async move { service::delete_job(&ctx.db, &ctx.scheduler, operator, id).await })
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/job/delete-list", tag = "管理后台 - 定时任务", summary = "批量删除定时任务", params(("ids" = Vec<i64>, Query)))]
async fn delete_job_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::select_ids(&params.required_long_list("ids")?)?;
    auth.has_permission("infra:job:delete").await?;
    let operator = auth.operator();
    detached(
        async move { service::delete_job_list(&ctx.db, &ctx.scheduler, operator, &ids).await },
    )
    .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(put, path = "/admin-api/infra/job/trigger", tag = "管理后台 - 定时任务", summary = "触发定时任务", params(("id" = i64, Query)))]
async fn trigger_job(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:job:trigger").await?;
    detached(async move { service::trigger_job(&ctx.scheduler, id).await }).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    post,
    path = "/admin-api/infra/job/sync",
    tag = "管理后台 - 定时任务",
    summary = "同步定时任务"
)]
async fn sync_job(State(ctx): State<InfraCtx>) -> Result<CommonResult<bool>> {
    detached(async move { service::sync_job(&ctx.scheduler).await }).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/infra/job/get", tag = "管理后台 - 定时任务", summary = "获得定时任务", params(("id" = i64, Query)))]
async fn get_job(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<JobRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:job:query").await?;
    let job = service::get_job(&ctx.db, id).await?;
    Ok(CommonResult::success(job.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/job/page",
    tag = "管理后台 - 定时任务",
    summary = "获得定时任务分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("handlerName" = Option<String>, Query)
    )
)]
async fn get_job_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<JobRespVo>>> {
    let page = params.page_param()?;
    auth.has_permission("infra:job:query").await?;
    let result = query_job_page(&ctx, &params, page).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

async fn query_job_page(
    ctx: &InfraCtx,
    params: &RequestParams,
    page: yudao_framework::common::pojo::PageParam,
) -> Result<PageResult<crate::entity::job::Model>> {
    service::get_job_page(
        &ctx.db,
        page,
        params.prop_string("name"),
        params.prop_i32("status")?,
        params.prop_string("handlerName"),
    )
    .await
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/job/export-excel",
    tag = "管理后台 - 定时任务",
    summary = "导出定时任务 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("handlerName" = Option<String>, Query)
    )
)]
async fn export_job(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<ExcelFile> {
    let page = params.page_param()?.without_paging();
    auth.has_permission("infra:job:export").await?;
    let list = query_job_page(&ctx, &params, page).await?.list;
    let dict = ctx.dict_table(&[dict_types::JOB_STATUS]).await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "任务编号",
            "任务名称",
            "任务状态",
            "处理器的名字",
            "处理器的参数",
            "CRON 表达式",
            "监控超时时间",
            "创建时间",
        ],
    );
    for job in list {
        sheet.push(excel_row![
            job.id,
            job.name,
            dict.cell(dict_types::JOB_STATUS, Some(job.status)),
            job.handler_name,
            job.handler_param,
            job.cron_expression,
            job.monitor_timeout,
            job.create_time,
        ]);
    }
    ExcelFile::write("定时任务.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/infra/job/get_next_times", tag = "管理后台 - 定时任务", summary = "获得定时任务的下 n 次执行时间", params(("id" = i64, Query), ("count" = Option<i32>, Query)))]
async fn get_job_next_times(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<Vec<JsonDateTime>>> {
    let id = params.required_long("id")?;
    let count = params
        .optional_long("count")?
        .unwrap_or(5)
        .clamp(i32::MIN as i64, i32::MAX as i64) as i32;
    auth.has_permission("infra:job:query").await?;
    let times = service::get_job_next_times(&ctx.db, id, count).await?;
    Ok(CommonResult::success(Some(
        times.into_iter().map(JsonDateTime).collect(),
    )))
}

#[utoipa::path(get, path = "/admin-api/infra/job-log/get", tag = "管理后台 - 定时任务日志", summary = "获得定时任务日志", params(("id" = i64, Query)))]
async fn get_job_log(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<JobLogRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:job:query").await?;
    let log = service::get_job_log(&ctx.db, id).await?;
    Ok(CommonResult::success(log.map(Into::into)))
}

/// 写操作交给独立任务执行：客户端断开时请求任务被取消，已开始的写库与调度更新仍要完成（Tomcat 不因断开而中止）。
async fn detached<T, F>(task: F) -> Result<T>
where
    T: Send + 'static,
    F: std::future::Future<Output = Result<T>> + Send + 'static,
{
    tokio::spawn(task)
        .await
        .map_err(|error| Error::internal(format!("任务执行异常：{error}")))?
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/job-log/page",
    tag = "管理后台 - 定时任务日志",
    summary = "获得定时任务日志分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("jobId" = Option<i64>, Query),
        ("handlerName" = Option<String>, Query),
        ("beginTime" = Option<String>, Query),
        ("endTime" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    )
)]
async fn get_job_log_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<JobLogRespVo>>> {
    let page = params.page_param()?;
    auth.has_permission("infra:job:query").await?;
    let result = service::get_job_log_page(&ctx.db, page, job_log_page_query(&params)?).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

fn job_log_page_query(params: &RequestParams) -> Result<JobLogPageQuery> {
    Ok(JobLogPageQuery {
        job_id: params.prop_i64("jobId")?,
        handler_name: params.prop_string("handlerName"),
        begin_time: params.prop_formatted_datetime("beginTime")?,
        end_time: params.prop_formatted_datetime("endTime")?,
        status: params.prop_i32("status")?,
    })
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/job-log/export-excel",
    tag = "管理后台 - 定时任务日志",
    summary = "导出定时任务日志 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("jobId" = Option<i64>, Query),
        ("handlerName" = Option<String>, Query),
        ("beginTime" = Option<String>, Query),
        ("endTime" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    )
)]
async fn export_job_log(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<ExcelFile> {
    let page = params.page_param()?.without_paging();
    auth.has_permission("infra:job:export").await?;
    let list = service::get_job_log_page(&ctx.db, page, job_log_page_query(&params)?)
        .await?
        .list;
    let dict = ctx.dict_table(&[dict_types::JOB_LOG_STATUS]).await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "日志编号",
            "任务编号",
            "处理器的名字",
            "处理器的参数",
            "第几次执行",
            "开始执行时间",
            "结束执行时间",
            "执行时长",
            "任务状态",
            "结果数据",
            "创建时间",
        ],
    );
    for log in list {
        sheet.push(excel_row![
            log.id,
            log.job_id,
            log.handler_name,
            log.handler_param,
            log.execute_index,
            log.begin_time,
            log.end_time,
            log.duration,
            dict.cell(dict_types::JOB_LOG_STATUS, Some(log.status)),
            log.result,
            log.create_time,
        ]);
    }
    ExcelFile::write("任务日志.xls", sheet).await
}
