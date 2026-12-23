use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, in_enum_message, not_empty};

use crate::entity::tenant_package;
use crate::support::json_long_set;

/// Java `TenantPackageSaveReqVO`。`menuIds` 是 `Set<Long>`：按 `HashSet` 顺序写 JSON 列，`null` 成员照写。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct TenantPackageSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
    pub remark: Option<String>,
    #[schema(required = true)]
    pub menu_ids: Option<LongSet>,
}

impl Validate for TenantPackageSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_empty(self.name.as_deref()), "套餐名不能为空")
            .check("status", self.status.is_some(), "状态不能为空")
            .check("menuIds", self.menu_ids.is_some(), "关联的菜单编号不能为空");
        if let Err(message) = in_enum_message(self.status, &[0, 1], "状态必须是 {value}") {
            v.check("status", false, message);
        }
        v.finish()
    }
}

/// Java `TenantPackageRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct TenantPackageRespVo {
    pub id: JsonLong,
    pub name: String,
    pub status: i32,
    pub remark: Option<String>,
    /// 按 Java `HashSet` 的遍历顺序，历史数据里的 `null` 成员原样返回。
    pub menu_ids: Option<Vec<Option<JsonLong>>>,
    pub create_time: JsonDateTime,
}

impl From<tenant_package::Model> for TenantPackageRespVo {
    fn from(model: tenant_package::Model) -> Self {
        Self {
            id: JsonLong(model.id),
            name: model.name,
            status: model.status.into(),
            remark: model.remark,
            menu_ids: json_long_set(Some(&model.menu_ids)),
            create_time: JsonDateTime(model.create_time),
        }
    }
}

/// Java `TenantPackageSimpleRespVO`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct TenantPackageSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
}
