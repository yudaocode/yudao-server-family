use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, not_empty};

use crate::entity::{job, job_log};

/// Java `JobSaveReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct JobSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub handler_name: Option<String>,
    pub handler_param: Option<String>,
    #[schema(required = true)]
    pub cron_expression: Option<String>,
    #[schema(required = true)]
    pub retry_count: Option<i32>,
    #[schema(required = true)]
    pub retry_interval: Option<i32>,
    pub monitor_timeout: Option<i32>,
}

impl Validate for JobSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_empty(self.name.as_deref()), "任务名称不能为空")
            .check(
                "handlerName",
                not_empty(self.handler_name.as_deref()),
                "处理器的名字不能为空",
            )
            .check(
                "cronExpression",
                not_empty(self.cron_expression.as_deref()),
                "CRON 表达式不能为空",
            )
            .check("retryCount", self.retry_count.is_some(), "重试次数不能为空")
            .check(
                "retryInterval",
                self.retry_interval.is_some(),
                "重试间隔不能为空",
            );
        v.finish()
    }
}

/// Java `JobRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct JobRespVo {
    pub id: JsonLong,
    pub name: String,
    pub status: i32,
    pub handler_name: String,
    pub handler_param: Option<String>,
    pub cron_expression: String,
    pub retry_count: i32,
    pub retry_interval: i32,
    pub monitor_timeout: i32,
    pub create_time: JsonDateTime,
}

impl From<job::Model> for JobRespVo {
    fn from(m: job::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            name: m.name,
            status: m.status.into(),
            handler_name: m.handler_name,
            handler_param: m.handler_param,
            cron_expression: m.cron_expression,
            retry_count: m.retry_count,
            retry_interval: m.retry_interval,
            monitor_timeout: m.monitor_timeout,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// Java `JobLogRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct JobLogRespVo {
    pub id: JsonLong,
    pub job_id: JsonLong,
    pub handler_name: String,
    pub handler_param: Option<String>,
    pub execute_index: i32,
    pub begin_time: JsonDateTime,
    pub end_time: Option<JsonDateTime>,
    pub duration: Option<i32>,
    pub status: i32,
    pub result: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<job_log::Model> for JobLogRespVo {
    fn from(m: job_log::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            job_id: JsonLong(m.job_id),
            handler_name: m.handler_name,
            handler_param: m.handler_param,
            execute_index: m.execute_index.into(),
            begin_time: JsonDateTime(m.begin_time),
            end_time: m.end_time.map(JsonDateTime),
            duration: m.duration,
            status: m.status.into(),
            result: m.result,
            create_time: JsonDateTime(m.create_time),
        }
    }
}
