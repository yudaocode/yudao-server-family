//! 字典，对应 Java `controller.admin.dict`、`service.dict`。两张表都是 `@TenantIgnore`，不分租户。

pub(crate) mod dict_data;
pub(crate) mod dict_type;

use axum::Router;
use sea_orm::{ConnectionTrait, DatabaseConnection};
use yudao_framework::Result;
use yudao_framework::dict::{DictDataApi, DictDataItem, DictTable};
use yudao_framework::security::BoxFuture;

use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Router::new()
        .merge(dict_type::admin_router())
        .merge(dict_data::admin_router())
}

/// 这些字典类型的全部数据（含停用），对应 `DictDataApi#getDictDataList`。
async fn dict_data_items<C: ConnectionTrait>(
    db: &C,
    dict_types: &[&str],
) -> Result<Vec<DictDataItem>> {
    Ok(dict_data::repo::select_list_by_dict_types(db, dict_types)
        .await?
        .into_iter()
        .map(|data| DictDataItem {
            dict_type: data.dict_type,
            value: data.value,
            label: data.label,
        })
        .collect())
}

/// 本模块导出、导入用的字典。
pub(crate) async fn load_dict_table<C: ConnectionTrait>(
    db: &C,
    dict_types: &[&str],
) -> Result<DictTable> {
    Ok(DictTable::new(dict_data_items(db, dict_types).await?))
}

/// 供其它模块（经 server 注入）使用的字典来源。
pub(crate) struct SystemDictDataApi(pub(crate) DatabaseConnection);

impl DictDataApi for SystemDictDataApi {
    fn get_dict_data_list<'a>(
        &'a self,
        dict_types: &'a [&'a str],
    ) -> BoxFuture<'a, Result<Vec<DictDataItem>>> {
        Box::pin(dict_data_items(&self.0, dict_types))
    }
}
