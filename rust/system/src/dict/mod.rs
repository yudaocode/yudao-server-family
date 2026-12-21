//! 字典，对应 Java `controller.admin.dict`、`service.dict`。两张表都是 `@TenantIgnore`，不分租户。

mod api;
pub(crate) mod dict_data;
pub(crate) mod dict_type;

use axum::Router;

use crate::Ctx;

pub(crate) use api::{SystemDictDataApi, load_dict_table};

pub(crate) use dict_data::app_router;

pub(crate) fn admin_router() -> Router<Ctx> {
    Router::new()
        .merge(dict_type::admin_router())
        .merge(dict_data::admin_router())
}
