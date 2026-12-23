//! 数据源配置的请求与响应 VO。

use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::Violations;

use crate::entity::data_source_config::Model;

/// Java `DataSourceConfigSaveReqVO`：各字段只要求非 null。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct DataSourceConfigSaveReqVo {
    pub(super) id: Option<i64>,
    #[schema(required = true)]
    pub(super) name: Option<String>,
    #[schema(required = true)]
    pub(super) url: Option<String>,
    #[schema(required = true)]
    pub(super) username: Option<String>,
    #[schema(required = true)]
    pub(super) password: Option<String>,
}

impl Validate for DataSourceConfigSaveReqVo {
    fn validate(&self) -> std::result::Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", self.name.is_some(), "数据源名称不能为空")
            .check("url", self.url.is_some(), "数据源连接不能为空")
            .check("username", self.username.is_some(), "用户名不能为空")
            .check("password", self.password.is_some(), "密码不能为空");
        v.finish()
    }
}

/// Java `DataSourceConfigRespVO`（不含密码）。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct DataSourceConfigRespVo {
    pub(super) id: JsonLong,
    pub(super) name: String,
    pub(super) url: String,
    pub(super) username: String,
    pub(super) create_time: Option<JsonDateTime>,
}

impl From<Model> for DataSourceConfigRespVo {
    fn from(m: Model) -> Self {
        Self {
            id: JsonLong(m.id),
            name: m.name,
            url: m.url,
            username: m.username,
            create_time: Some(JsonDateTime(m.create_time)),
        }
    }
}
