//! 授权配置。

/// 合并后的授权配置（JustAuth `AuthConfig` 中用到的项）。含密钥，不派生 `Debug`。
pub(crate) struct AuthConfig {
    pub client_id: String,
    pub client_secret: String,
    pub agent_id: Option<String>,
    pub redirect_uri: Option<String>,
}
