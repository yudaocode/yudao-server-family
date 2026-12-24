//! 日志写入与查询，对应 Java `ApiAccessLogServiceImpl`、`ApiErrorLogServiceImpl`。

use chrono::NaiveDateTime;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::{NotSet, Set},
    ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::apilog::{ApiAccessLog, ApiErrorLog};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::not_deleted;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use crate::entity::{api_access_log as access, api_error_log as error};
use crate::enums::api_error_log_process_status;
use crate::enums::error_code::{API_ERROR_LOG_NOT_FOUND, API_ERROR_LOG_PROCESSED};

fn truncate(value: &str, max: usize) -> String {
    value.chars().take(max).collect()
}

pub(crate) async fn create_api_access_log<C: ConnectionTrait>(
    db: &C,
    log: ApiAccessLog,
) -> Result<()> {
    let now = yudao_framework::common::util::time::now();
    let model = access::ActiveModel {
        trace_id: Set(log.trace_id),
        user_id: Set(log.user_id),
        user_type: Set(log.user_type),
        application_name: Set(log.application_name),
        request_method: Set(log.request_method),
        request_url: Set(truncate(&log.request_url, 255)),
        request_params: Set(log.request_params),
        response_body: Set(None),
        user_ip: Set(log.user_ip),
        user_agent: Set(truncate(&log.user_agent, 512)),
        operate_module: Set(log.operate_module),
        operate_name: Set(log.operate_name),
        // 没有匹配到处理器时 Java 不设置，MyBatis 不写 null 字段，取列默认值 0
        operate_type: match log.operate_type {
            Some(operate_type) => Set(Some(operate_type)),
            None => NotSet,
        },
        begin_time: Set(log.begin_time),
        end_time: Set(log.end_time),
        duration: Set(log.duration),
        result_code: Set(log.result_code),
        result_msg: Set(Some(log.result_msg)),
        // 异步写入时没有登录用户，MyBatis-Plus 的填充列显式写 NULL
        creator: Set(None),
        updater: Set(None),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(log.tenant_id),
        ..Default::default()
    };
    yudao_framework::db::insert(db, model)
        .await?
        .exec(db)
        .await?;
    Ok(())
}

pub(crate) async fn create_api_error_log<C: ConnectionTrait>(
    db: &C,
    log: ApiErrorLog,
) -> Result<()> {
    let now = yudao_framework::common::util::time::now();
    let model = error::ActiveModel {
        trace_id: Set(log.trace_id),
        user_id: Set(log.user_id),
        user_type: Set(log.user_type),
        application_name: Set(log.application_name),
        request_method: Set(log.request_method),
        request_url: Set(truncate(&log.request_url, 255)),
        request_params: Set(log.request_params),
        user_ip: Set(log.user_ip),
        user_agent: Set(truncate(&log.user_agent, 512)),
        exception_time: Set(log.exception_time),
        exception_name: Set(truncate(&log.exception_name, 128)),
        exception_message: Set(log.exception_message),
        exception_root_cause_message: Set(log.exception_root_cause_message),
        exception_stack_trace: Set(log.exception_stack_trace),
        exception_class_name: Set(truncate(&log.exception_class_name, 512)),
        exception_file_name: Set(truncate(&log.exception_file_name, 512)),
        exception_method_name: Set(truncate(&log.exception_method_name, 512)),
        exception_line_number: Set(log.exception_line_number),
        process_status: Set(api_error_log_process_status::INIT),
        creator: Set(Some(log.user_id.to_string())),
        updater: Set(Some(log.user_id.to_string())),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(log.tenant_id),
        ..Default::default()
    };
    yudao_framework::db::insert(db, model)
        .await?
        .exec(db)
        .await?;
    Ok(())
}

fn between<C: ColumnTrait>(column: C, range: [Option<NaiveDateTime>; 2]) -> sea_orm::Condition {
    let condition = sea_orm::Condition::all();
    match range {
        [Some(begin), Some(end)] => condition.add(column.between(begin, end)),
        [Some(begin), None] => condition.add(column.gte(begin)),
        [None, Some(end)] => condition.add(column.lte(end)),
        [None, None] => condition,
    }
}

pub(crate) struct AccessLogPageQuery {
    pub user_id: Option<i64>,
    pub user_type: Option<i32>,
    pub application_name: Option<String>,
    pub request_url: Option<String>,
    pub begin_time: [Option<NaiveDateTime>; 2],
    pub duration: Option<i32>,
    pub result_code: Option<i32>,
}

pub(crate) async fn get_api_access_log_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    query: AccessLogPageQuery,
) -> Result<PageResult<access::Model>> {
    use access::Column;
    let mut select = access::Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(access::Entity));
    if let Some(value) = query.user_id {
        select = select.filter(Column::UserId.eq(value));
    }
    if let Some(value) = query.user_type {
        select = select.filter(Column::UserType.eq(value));
    }
    if let Some(value) = query.application_name.filter(|value| !value.is_empty()) {
        select = select.filter(Column::ApplicationName.eq(value));
    }
    if let Some(value) = query.request_url.filter(|value| has_text(value)) {
        select = select.filter(Column::RequestUrl.contains(value));
    }
    select = select.filter(between(Column::BeginTime, query.begin_time));
    if let Some(value) = query.duration {
        select = select.filter(Column::Duration.gte(value));
    }
    if let Some(value) = query.result_code {
        select = select.filter(Column::ResultCode.eq(value));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

pub(crate) async fn get_api_access_log<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<access::Model>> {
    use access::Column;
    Ok(access::Entity::find()
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(access::Entity))
        .one(db)
        .await?)
}

pub(crate) struct ErrorLogPageQuery {
    pub user_id: Option<i64>,
    pub user_type: Option<i32>,
    pub application_name: Option<String>,
    pub request_url: Option<String>,
    pub exception_time: [Option<NaiveDateTime>; 2],
    pub process_status: Option<i32>,
}

pub(crate) async fn get_api_error_log_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    query: ErrorLogPageQuery,
) -> Result<PageResult<error::Model>> {
    use error::Column;
    let mut select = error::Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(error::Entity));
    if let Some(value) = query.user_id {
        select = select.filter(Column::UserId.eq(value));
    }
    if let Some(value) = query.user_type {
        select = select.filter(Column::UserType.eq(value));
    }
    if let Some(value) = query.application_name.filter(|value| !value.is_empty()) {
        select = select.filter(Column::ApplicationName.eq(value));
    }
    if let Some(value) = query.request_url.filter(|value| has_text(value)) {
        select = select.filter(Column::RequestUrl.contains(value));
    }
    select = select.filter(between(Column::ExceptionTime, query.exception_time));
    if let Some(value) = query.process_status {
        select = select.filter(Column::ProcessStatus.eq(value));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

pub(crate) async fn get_api_error_log<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<error::Model>> {
    use error::Column;
    Ok(error::Entity::find()
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(error::Entity))
        .one(db)
        .await?)
}

/// Java `updateApiErrorLogProcess`：已处理的不能再处理；处理状态取值不校验。
pub(crate) async fn update_api_error_log_process<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
    process_status: i32,
    process_user_id: i64,
) -> Result<()> {
    use error::Column;
    let log = get_api_error_log(db, tenant, id)
        .await?
        .ok_or_else(|| Error::service(API_ERROR_LOG_NOT_FOUND))?;
    if log.process_status != api_error_log_process_status::INIT {
        return Err(Error::service(API_ERROR_LOG_PROCESSED));
    }
    // 超出列宽的值 Java 交给数据库拒绝
    let process_status = i16::try_from(process_status).map_err(Error::internal)?;
    let now = yudao_framework::common::util::time::now();
    error::Entity::update_many()
        .col_expr(Column::ProcessStatus, Expr::value(process_status))
        .col_expr(Column::ProcessUserId, Expr::value(process_user_id as i32))
        .col_expr(Column::ProcessTime, Expr::value(now))
        .col_expr(Column::Updater, Expr::value(process_user_id.to_string()))
        .col_expr(Column::UpdateTime, Expr::value(now))
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .exec(db)
        .await?;
    Ok(())
}
