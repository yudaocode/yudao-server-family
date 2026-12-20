//! 字典数据来源：由 system 实现 [`DictDataApi`]，server 注入，对应 Java `DictDataCommonApi`。

use std::sync::Arc;

use super::table::DictTable;
use crate::common::exception::Result;
use crate::security::BoxFuture;

/// 一条字典数据。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DictDataItem {
    pub dict_type: String,
    pub value: String,
    pub label: String,
}

/// 字典数据来源，对应 Java `DictDataCommonApi#getDictDataList`。
pub trait DictDataApi: Send + Sync + 'static {
    /// 这些字典类型的全部数据（含停用），按排序升序。
    fn get_dict_data_list<'a>(
        &'a self,
        dict_types: &'a [&'a str],
    ) -> BoxFuture<'a, Result<Vec<DictDataItem>>>;
}

/// 注入到各模块的字典来源。
#[derive(Clone)]
pub struct Dicts(Arc<dyn DictDataApi>);

impl Dicts {
    pub fn new(api: impl DictDataApi) -> Self {
        Self(Arc::new(api))
    }

    /// 加载这些字典类型，供一次导出或导入使用。
    pub async fn load(&self, dict_types: &[&str]) -> Result<DictTable> {
        Ok(DictTable::new(self.0.get_dict_data_list(dict_types).await?))
    }
}
