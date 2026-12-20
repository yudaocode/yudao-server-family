use serde::Serialize;
use utoipa::ToSchema;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;

use crate::entity::{login_log, operate_log};

/// Java `OperateLogRespVO`。`userName` 由 easy-trans 按 `userId` 翻译为用户昵称。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct OperateLogRespVo {
    pub id: JsonLong,
    pub trace_id: String,
    pub user_id: JsonLong,
    pub user_name: Option<String>,
    pub user_type: i32,
    pub r#type: String,
    pub sub_type: String,
    pub biz_id: JsonLong,
    pub action: String,
    pub extra: String,
    pub request_method: Option<String>,
    pub request_url: Option<String>,
    pub user_ip: Option<String>,
    pub user_agent: Option<String>,
    pub create_time: JsonDateTime,
}

impl OperateLogRespVo {
    pub(super) fn new(model: operate_log::Model, user_name: Option<String>) -> Self {
        Self {
            id: JsonLong(model.id),
            trace_id: model.trace_id,
            user_id: JsonLong(model.user_id),
            user_name,
            user_type: model.user_type.into(),
            r#type: model.r#type,
            sub_type: model.sub_type,
            biz_id: JsonLong(model.biz_id),
            action: model.action,
            extra: model.extra,
            request_method: model.request_method,
            request_url: model.request_url,
            user_ip: model.user_ip,
            user_agent: model.user_agent,
            create_time: JsonDateTime(model.create_time),
        }
    }
}

/// Java `LoginLogRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct LoginLogRespVo {
    pub id: JsonLong,
    pub log_type: i32,
    pub user_id: JsonLong,
    pub user_type: i32,
    pub trace_id: String,
    pub username: String,
    pub result: i32,
    pub user_ip: String,
    pub user_agent: String,
    pub create_time: JsonDateTime,
}

impl From<login_log::Model> for LoginLogRespVo {
    fn from(model: login_log::Model) -> Self {
        Self {
            id: JsonLong(model.id),
            log_type: model.log_type as i32,
            user_id: JsonLong(model.user_id),
            user_type: model.user_type.into(),
            trace_id: model.trace_id,
            username: model.username,
            result: model.result.into(),
            user_ip: model.user_ip,
            user_agent: model.user_agent,
            create_time: JsonDateTime(model.create_time),
        }
    }
}
