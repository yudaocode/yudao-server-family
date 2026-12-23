use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, length, not_blank, not_empty};

use crate::entity::config;

/// Java `ConfigSaveReqVO`（没有 `type` 字段）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct ConfigSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub category: Option<String>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub key: Option<String>,
    #[schema(required = true)]
    pub value: Option<String>,
    #[schema(required = true)]
    pub visible: Option<bool>,
    pub remark: Option<String>,
}

impl Validate for ConfigSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check(
            "category",
            not_empty(self.category.as_deref()),
            "参数分组不能为空",
        )
        .check(
            "category",
            length(self.category.as_deref(), 0, 50),
            "参数名称不能超过 50 个字符",
        )
        .check("name", not_blank(self.name.as_deref()), "参数名称不能为空")
        .check(
            "name",
            length(self.name.as_deref(), 0, 100),
            "参数名称不能超过 100 个字符",
        )
        .check(
            "key",
            not_blank(self.key.as_deref()),
            "参数键名长度不能为空",
        )
        .check(
            "key",
            length(self.key.as_deref(), 0, 100),
            "参数键名长度不能超过 100 个字符",
        )
        .check(
            "value",
            not_blank(self.value.as_deref()),
            "参数键值不能为空",
        )
        .check(
            "value",
            length(self.value.as_deref(), 0, 500),
            "参数键值长度不能超过 500 个字符",
        )
        .check("visible", self.visible.is_some(), "是否可见不能为空");
        v.finish()
    }
}

/// Java `ConfigRespVO`：`key` 对应列 `config_key`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct ConfigRespVo {
    pub id: JsonLong,
    pub category: String,
    pub name: String,
    pub key: String,
    pub value: String,
    pub r#type: i32,
    pub visible: bool,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<config::Model> for ConfigRespVo {
    fn from(model: config::Model) -> Self {
        Self {
            id: JsonLong(model.id),
            category: model.category,
            name: model.name,
            key: model.config_key,
            value: model.value,
            r#type: model.r#type.into(),
            visible: model.visible,
            remark: model.remark,
            create_time: JsonDateTime(model.create_time),
        }
    }
}
