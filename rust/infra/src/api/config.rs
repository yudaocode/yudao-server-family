//! Java `ConfigApi`。

use sea_orm::ConnectionTrait;
use yudao_framework::Result;

/// Java `ConfigApi#getConfigValueByKey`：按键读参数配置的值，不校验可见性；不存在为 `None`。
/// `infra_config` 没有租户列。
pub async fn get_config_value_by_key<C: ConnectionTrait>(
    db: &C,
    key: &str,
) -> Result<Option<String>> {
    crate::config::get_config_value_for_api(db, key).await
}
