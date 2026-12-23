use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, length, not_blank};

use crate::entity::dict_type;

/// Java `DictTypeSaveReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct DictTypeSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub r#type: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
    pub remark: Option<String>,
}

impl Validate for DictTypeSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_blank(self.name.as_deref()), "字典名称不能为空")
            .check(
                "name",
                length(self.name.as_deref(), 0, 100),
                "字典类型名称长度不能超过100个字符",
            )
            .check("type", self.r#type.is_some(), "字典类型不能为空")
            .check(
                "type",
                length(self.r#type.as_deref(), 0, 100),
                "字典类型类型长度不能超过 100 个字符",
            )
            .check("status", self.status.is_some(), "状态不能为空");
        v.finish()
    }
}

/// Java `DictTypeRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct DictTypeRespVo {
    pub id: JsonLong,
    pub name: String,
    pub r#type: String,
    pub status: i32,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<dict_type::Model> for DictTypeRespVo {
    fn from(model: dict_type::Model) -> Self {
        Self {
            id: JsonLong(model.id),
            name: model.name,
            r#type: model.r#type,
            status: model.status.into(),
            remark: model.remark,
            create_time: JsonDateTime(model.create_time),
        }
    }
}

/// Java `DictTypeSimpleRespVO`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct DictTypeSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
    pub r#type: String,
}
