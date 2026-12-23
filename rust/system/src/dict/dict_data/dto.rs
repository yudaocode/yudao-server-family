use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, in_enum_message, length, not_blank};

use crate::entity::dict_data;

/// Java `DictDataSaveReqVO`。`cssClass` 的更新策略是 `ALWAYS`：传 `null` 也会写成 `NULL`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct DictDataSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub sort: Option<i32>,
    #[schema(required = true)]
    pub label: Option<String>,
    #[schema(required = true)]
    pub value: Option<String>,
    #[schema(required = true)]
    pub dict_type: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
    pub color_type: Option<String>,
    pub css_class: Option<String>,
    pub remark: Option<String>,
}

impl Validate for DictDataSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("sort", self.sort.is_some(), "显示顺序不能为空")
            .check(
                "label",
                not_blank(self.label.as_deref()),
                "字典标签不能为空",
            )
            .check(
                "label",
                length(self.label.as_deref(), 0, 100),
                "字典标签长度不能超过100个字符",
            )
            .check(
                "value",
                not_blank(self.value.as_deref()),
                "字典键值不能为空",
            )
            .check(
                "value",
                length(self.value.as_deref(), 0, 100),
                "字典键值长度不能超过100个字符",
            )
            .check(
                "dictType",
                not_blank(self.dict_type.as_deref()),
                "字典类型不能为空",
            )
            .check(
                "dictType",
                length(self.dict_type.as_deref(), 0, 100),
                "字典类型长度不能超过100个字符",
            )
            .check("status", self.status.is_some(), "状态不能为空");
        if let Err(message) = in_enum_message(self.status, &[0, 1], "修改状态必须是 {value}")
        {
            v.check("status", false, message);
        }
        v.finish()
    }
}

/// Java `DictDataRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct DictDataRespVo {
    pub id: JsonLong,
    pub sort: i32,
    pub label: String,
    pub value: String,
    pub dict_type: String,
    pub status: i32,
    pub color_type: Option<String>,
    pub css_class: Option<String>,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<dict_data::Model> for DictDataRespVo {
    fn from(model: dict_data::Model) -> Self {
        Self {
            id: JsonLong(model.id),
            sort: model.sort,
            label: model.label,
            value: model.value,
            dict_type: model.dict_type,
            status: model.status.into(),
            color_type: model.color_type,
            css_class: model.css_class,
            remark: model.remark,
            create_time: JsonDateTime(model.create_time),
        }
    }
}

/// Java `AppDictDataRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AppDictDataRespVo {
    #[schema(value_type = i64)]
    pub id: JsonLong,
    pub label: String,
    pub value: String,
    pub dict_type: String,
}

/// Java `DictDataSimpleRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct DictDataSimpleRespVo {
    pub dict_type: String,
    pub value: String,
    pub label: String,
    pub color_type: Option<String>,
    pub css_class: Option<String>,
}
