use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, length, not_blank};

use crate::entity::menu;

/// Java `MenuSaveVO`。`permission` 的 `@Size` 没写文案，用 Hibernate 中文默认文案。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MenuSaveVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    pub permission: Option<String>,
    #[schema(required = true)]
    pub r#type: Option<i32>,
    #[schema(required = true)]
    pub sort: Option<i32>,
    #[schema(required = true)]
    pub parent_id: Option<i64>,
    pub path: Option<String>,
    pub icon: Option<String>,
    pub component: Option<String>,
    pub component_name: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
    pub visible: Option<bool>,
    pub keep_alive: Option<bool>,
    pub always_show: Option<bool>,
}

impl Validate for MenuSaveVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", not_blank(self.name.as_deref()), "菜单名称不能为空")
            .check(
                "name",
                length(self.name.as_deref(), 0, 50),
                "菜单名称长度不能超过50个字符",
            )
            .check(
                "permission",
                length(self.permission.as_deref(), 0, 100),
                "个数必须在0和100之间",
            )
            .check("type", self.r#type.is_some(), "菜单类型不能为空")
            .check("sort", self.sort.is_some(), "显示顺序不能为空")
            .check("parentId", self.parent_id.is_some(), "父菜单 ID 不能为空")
            .check(
                "path",
                length(self.path.as_deref(), 0, 200),
                "路由地址不能超过200个字符",
            )
            .check(
                "component",
                length(self.component.as_deref(), 0, 200),
                "组件路径不能超过255个字符",
            )
            .check("status", self.status.is_some(), "状态不能为空");
        v.finish()
    }
}

/// Java `MenuRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MenuRespVo {
    pub id: JsonLong,
    pub name: String,
    pub permission: String,
    pub r#type: i32,
    pub sort: i32,
    pub parent_id: JsonLong,
    pub path: Option<String>,
    pub icon: Option<String>,
    pub component: Option<String>,
    pub component_name: Option<String>,
    pub status: i32,
    pub visible: bool,
    pub keep_alive: bool,
    pub always_show: bool,
    pub create_time: JsonDateTime,
}

impl From<menu::Model> for MenuRespVo {
    fn from(menu: menu::Model) -> Self {
        Self {
            id: JsonLong(menu.id),
            name: menu.name,
            permission: menu.permission,
            r#type: menu.r#type.into(),
            sort: menu.sort,
            parent_id: JsonLong(menu.parent_id),
            path: menu.path,
            icon: menu.icon,
            component: menu.component,
            component_name: menu.component_name,
            status: menu.status.into(),
            visible: menu.visible,
            keep_alive: menu.keep_alive,
            always_show: menu.always_show,
            create_time: JsonDateTime(menu.create_time),
        }
    }
}

/// Java `MenuSimpleRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MenuSimpleRespVo {
    pub id: JsonLong,
    pub name: String,
    pub parent_id: JsonLong,
    pub r#type: i32,
}
