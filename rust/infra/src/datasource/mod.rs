//! 数据源配置，对应 Java `DataSourceConfigController`、`DataSourceConfigServiceImpl`。
//!
//! `infra_data_source_config` 忽略租户（`DataSourceConfigDO` 标注 `@TenantIgnore`）。密码按 Java
//! `EncryptTypeHandler` 用 AES 加密后存储，响应不含密码。编号 0 是本服务连接的主库（Java 取
//! `spring.datasource.dynamic` 的 primary），不落库。
//!
//! 保存前的连接校验：Java 用 JDBC `DriverManager` 尝试连接；这里只编入了 MySQL 与 PostgreSQL 驱动，
//! 只能校验 `jdbc:mysql://`、`jdbc:postgresql://` 地址，其它数据库的地址一律视为无法连接（1_001_007_001）。

use std::time::Duration;

use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use percent_encoding::{NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectOptions, Database, DatabaseConnection, EntityTrait,
    QueryFilter, QueryOrder,
};
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::Violations;
use yudao_framework::db::{mark_deleted, not_deleted};
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use crate::InfraCtx;
use crate::entity::data_source_config::{ActiveModel, Column, Entity, Model};
use crate::error_code::{DATA_SOURCE_CONFIG_NOT_EXISTS, DATA_SOURCE_CONFIG_NOT_OK};

/// 主库的编号，对应 Java `DataSourceConfigDO.ID_MASTER`。
pub(crate) const ID_MASTER: i64 = 0;
/// 主库名，对应 Java `spring.datasource.dynamic.primary` 的默认值。
const MASTER_NAME: &str = "master";
/// 连接校验的超时。
pub(crate) const CONNECT_TIMEOUT: Duration = Duration::from_secs(5);

/// 数据源配置模块的设置：主库连接串与字段加密密钥。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Clone)]
pub(crate) struct DataSourceSettings {
    pub master_url: Option<String>,
    pub encryptor_password: String,
}

impl Default for DataSourceSettings {
    fn default() -> Self {
        Self {
            master_url: None,
            encryptor_password: yudao_framework::db::encrypt::DEFAULT_ENCRYPTOR_PASSWORD.into(),
        }
    }
}

// ========== DTO ==========

/// Java `DataSourceConfigSaveReqVO`：各字段只要求非 null。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct DataSourceConfigSaveReqVo {
    id: Option<i64>,
    name: Option<String>,
    url: Option<String>,
    username: Option<String>,
    password: Option<String>,
}

impl Validate for DataSourceConfigSaveReqVo {
    fn validate(&self) -> std::result::Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", self.name.is_some(), "数据源名称不能为空")
            .check("url", self.url.is_some(), "数据源连接不能为空")
            .check("username", self.username.is_some(), "用户名不能为空")
            .check("password", self.password.is_some(), "密码不能为空");
        v.finish()
    }
}

/// Java `DataSourceConfigRespVO`（不含密码）。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct DataSourceConfigRespVo {
    id: JsonLong,
    name: String,
    url: String,
    username: String,
    create_time: Option<JsonDateTime>,
}

impl From<Model> for DataSourceConfigRespVo {
    fn from(m: Model) -> Self {
        Self {
            id: JsonLong(m.id),
            name: m.name,
            url: m.url,
            username: m.username,
            create_time: Some(JsonDateTime(m.create_time)),
        }
    }
}

// ========== 连接串 ==========

/// 主库展示时保留的连接参数（非敏感项）；其它参数（证书与密钥路径、`password`、`options` 等）一律不展示。
const MASTER_PARAM_ALLOWLIST: &[&str] = &[
    "ssl-mode",
    "sslmode",
    "charset",
    "collation",
    "timezone",
    "application_name",
];

/// 本服务的连接串（`mysql://user:pass@host:port/db?...`）转成 Java 风格的主库配置：JDBC 地址与用户名。
///
/// 按 URL 结构解析，只拼出 `jdbc:{类型}://{主机}[:{端口}]/{库名}` 与白名单参数，密码与其它参数不出现在响应里；
/// 解析失败或不是 MySQL / PostgreSQL 时不展示主库。
fn master_config(url: &str) -> Option<DataSourceConfigRespVo> {
    let parsed = url::Url::parse(url).ok()?;
    let jdbc_scheme = match parsed.scheme() {
        "mysql" => "mysql",
        "postgres" | "postgresql" => "postgresql",
        _ => return None,
    };
    let mut address = parsed.host_str().unwrap_or_default().to_owned();
    if let Some(port) = parsed.port() {
        address.push_str(&format!(":{port}"));
    }
    let params: Vec<String> = parsed
        .query_pairs()
        .filter(|(key, _)| MASTER_PARAM_ALLOWLIST.contains(&key.as_ref()))
        .map(|(key, value)| format!("{key}={}", utf8_percent_encode(&value, NON_ALPHANUMERIC)))
        .collect();
    let mut jdbc = format!("jdbc:{jdbc_scheme}://{address}{}", parsed.path());
    if !params.is_empty() {
        jdbc.push('?');
        jdbc.push_str(&params.join("&"));
    }
    Some(DataSourceConfigRespVo {
        id: JsonLong(ID_MASTER),
        name: MASTER_NAME.into(),
        url: jdbc,
        username: percent_decode_str(parsed.username())
            .decode_utf8_lossy()
            .into_owned(),
        create_time: None,
    })
}

/// JDBC 地址转成驱动可用的连接串，只支持编入了驱动的 MySQL（`jdbc:mysql://host:port/db?参数`）与
/// PostgreSQL（`jdbc:postgresql://host:port/db?参数`）；其它地址返回 `None`。
///
/// JDBC 参数驱动大多不识别：MySQL 的参数（`useSSL` 等）全部丢弃；PostgreSQL 保留 `sslmode`，`currentSchema`
/// 换成 `options=-c search_path=…`（pgjdbc 同样以它作为连接的当前 schema），其余丢弃。
pub(crate) fn jdbc_to_driver_url(jdbc: &str, username: &str, password: &str) -> Option<String> {
    let jdbc = jdbc.trim();
    let (scheme, rest) = match jdbc.strip_prefix("jdbc:mysql://") {
        Some(rest) => ("mysql", rest),
        None => ("postgres", jdbc.strip_prefix("jdbc:postgresql://")?),
    };
    let (address, query) = rest.split_once('?').unwrap_or((rest, ""));
    if address.is_empty() {
        return None;
    }
    let user = utf8_percent_encode(username, NON_ALPHANUMERIC);
    let password = utf8_percent_encode(password, NON_ALPHANUMERIC);
    let mut url = format!("{scheme}://{user}:{password}@{address}");
    if scheme == "postgres" {
        let params: Vec<String> = url::form_urlencoded::parse(query.as_bytes())
            .filter_map(|(key, value)| match key.as_ref() {
                "sslmode" => Some(format!(
                    "sslmode={}",
                    utf8_percent_encode(&value, NON_ALPHANUMERIC)
                )),
                "currentSchema" => {
                    // options 按空白切分参数：空白与反斜杠前加反斜杠，整个值只作为 search_path 一项设置
                    let mut escaped = String::new();
                    for c in value.chars() {
                        if c == '\\' || c.is_ascii_whitespace() {
                            escaped.push('\\');
                        }
                        escaped.push(c);
                    }
                    Some(format!(
                        "options={}",
                        utf8_percent_encode(&format!("-c search_path={escaped}"), NON_ALPHANUMERIC)
                    ))
                }
                _ => None,
            })
            .collect();
        if !params.is_empty() {
            url.push('?');
            url.push_str(&params.join("&"));
        }
    }
    Some(url)
}

/// 对应 Java `JdbcUtils.isConnectionOK`：能建立连接即为成功。
async fn is_connection_ok(url: &str, username: &str, password: &str) -> bool {
    let Some(url) = jdbc_to_driver_url(url, username, password) else {
        return false;
    };
    let mut options = ConnectOptions::new(url);
    options
        .connect_timeout(CONNECT_TIMEOUT)
        .acquire_timeout(CONNECT_TIMEOUT)
        .max_connections(1)
        .sqlx_logging(false);
    match Database::connect(options).await {
        Ok(db) => {
            let ok = db.ping().await.is_ok();
            let _ = db.close().await;
            ok
        }
        Err(_) => false,
    }
}

// ========== Service ==========

fn configs() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

async fn select_by_id(db: &DatabaseConnection, id: i64) -> Result<Option<Model>> {
    Ok(configs().filter(Column::Id.eq(id)).one(db).await?)
}

async fn validate_connection_ok(url: &str, username: &str, password: &str) -> Result<()> {
    if is_connection_ok(url, username, password).await {
        Ok(())
    } else {
        Err(Error::service(DATA_SOURCE_CONFIG_NOT_OK))
    }
}

fn encrypt(settings: &DataSourceSettings, password: &str) -> Result<String> {
    yudao_framework::db::encrypt::encrypt(password, &settings.encryptor_password)
        .map_err(Error::internal)
}

async fn create_data_source_config(
    ctx: &InfraCtx,
    operator: Option<String>,
    req: DataSourceConfigSaveReqVo,
) -> Result<i64> {
    let (name, url, username, password) = (
        req.name.unwrap_or_default(),
        req.url.unwrap_or_default(),
        req.username.unwrap_or_default(),
        req.password.unwrap_or_default(),
    );
    validate_connection_ok(&url, &username, &password).await?;
    let now = yudao_framework::common::util::time::now();
    let model = ActiveModel {
        name: Set(name),
        url: Set(url),
        username: Set(username),
        password: Set(encrypt(&ctx.datasource, &password)?),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    Ok(yudao_framework::db::insert(&ctx.db, model)
        .await?
        .exec_with_returning(&ctx.db)
        .await?
        .id)
}

async fn update_data_source_config(
    ctx: &InfraCtx,
    operator: Option<String>,
    req: DataSourceConfigSaveReqVo,
) -> Result<()> {
    let Some(id) = req.id else {
        return Err(Error::service(DATA_SOURCE_CONFIG_NOT_EXISTS));
    };
    if select_by_id(&ctx.db, id).await?.is_none() {
        return Err(Error::service(DATA_SOURCE_CONFIG_NOT_EXISTS));
    }
    let (name, url, username, password) = (
        req.name.unwrap_or_default(),
        req.url.unwrap_or_default(),
        req.username.unwrap_or_default(),
        req.password.unwrap_or_default(),
    );
    validate_connection_ok(&url, &username, &password).await?;
    Entity::update_many()
        .col_expr(Column::Name, Expr::value(name))
        .col_expr(Column::Url, Expr::value(url))
        .col_expr(Column::Username, Expr::value(username))
        .col_expr(
            Column::Password,
            Expr::value(encrypt(&ctx.datasource, &password)?),
        )
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        )
        .filter(Column::Id.eq(id))
        .filter(not_deleted(Entity))
        .exec(&ctx.db)
        .await?;
    Ok(())
}

async fn delete_data_source_config_list(db: &DatabaseConnection, ids: &[i64]) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted(Entity::update_many())
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

// ========== Handler ==========

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/infra/data-source-config/create",
                permission(post(create), "infra:data-source-config:create"),
            )
            .route(
                "/infra/data-source-config/update",
                permission(put(update), "infra:data-source-config:update"),
            )
            .route(
                "/infra/data-source-config/delete",
                permission(delete(delete_one), "infra:data-source-config:delete"),
            )
            .route(
                "/infra/data-source-config/delete-list",
                permission(delete(delete_list), "infra:data-source-config:delete"),
            )
            .route(
                "/infra/data-source-config/get",
                permission(get(get_one), "infra:data-source-config:query"),
            )
            .route(
                "/infra/data-source-config/list",
                permission(get(list), "infra:data-source-config:query"),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/infra/data-source-config/create", tag = "管理后台 - 数据源配置", summary = "创建数据源配置", request_body = DataSourceConfigSaveReqVo)]
async fn create(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DataSourceConfigSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = create_data_source_config(&ctx, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/infra/data-source-config/update", tag = "管理后台 - 数据源配置", summary = "更新数据源配置", request_body = DataSourceConfigSaveReqVo)]
async fn update(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DataSourceConfigSaveReqVo>,
) -> Result<CommonResult<bool>> {
    update_data_source_config(&ctx, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/data-source-config/delete", tag = "管理后台 - 数据源配置", summary = "删除数据源配置", params(("id" = i64, Query)))]
async fn delete_one(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    if select_by_id(&ctx.db, id).await?.is_none() {
        return Err(Error::service(DATA_SOURCE_CONFIG_NOT_EXISTS));
    }
    delete_data_source_config_list(&ctx.db, &[id]).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/data-source-config/delete-list", tag = "管理后台 - 数据源配置", summary = "批量删除数据源配置", params(("ids" = Vec<i64>, Query)))]
async fn delete_list(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    delete_data_source_config_list(&ctx.db, &params.required_long_list("ids")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/infra/data-source-config/get", tag = "管理后台 - 数据源配置", summary = "获得数据源配置", params(("id" = i64, Query)))]
async fn get_one(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<DataSourceConfigRespVo>> {
    let id = params.required_long("id")?;
    if id == ID_MASTER {
        return Ok(CommonResult::success(
            ctx.datasource.master_url.as_deref().and_then(master_config),
        ));
    }
    Ok(CommonResult::success(
        select_by_id(&ctx.db, id).await?.map(Into::into),
    ))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/data-source-config/list",
    tag = "管理后台 - 数据源配置",
    summary = "获得数据源配置列表"
)]
async fn list(State(ctx): State<InfraCtx>) -> Result<CommonResult<Vec<DataSourceConfigRespVo>>> {
    let mut result: Vec<DataSourceConfigRespVo> = ctx
        .datasource
        .master_url
        .as_deref()
        .and_then(master_config)
        .into_iter()
        .collect();
    result.extend(
        configs()
            .order_by_asc(Column::Id)
            .all(&ctx.db)
            .await?
            .into_iter()
            .map(Into::into),
    );
    Ok(CommonResult::success(Some(result)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn url_conversion() {
        let master =
            master_config("mysql://root:p%40ss@127.0.0.1:3306/yudao?ssl-mode=disabled").unwrap();
        assert_eq!(
            master.url,
            "jdbc:mysql://127.0.0.1:3306/yudao?ssl-mode=disabled"
        );
        assert_eq!(master.username, "root");
        // 密码、证书与未知参数都不展示；用户名解码；IPv6 主机保留方括号
        let master = master_config(
            "postgres://ro%20ot:secret-pw@[::1]:5432/yudao?sslmode=require&sslkey=/k/client.key&password=leak&application_name=yd",
        )
        .unwrap();
        assert_eq!(
            master.url,
            "jdbc:postgresql://[::1]:5432/yudao?sslmode=require&application_name=yd"
        );
        assert_eq!(master.username, "ro ot");
        let json = serde_json::to_string(&master).unwrap();
        assert!(
            !json.contains("secret-pw") && !json.contains("leak") && !json.contains("client.key"),
            "{json}"
        );
        assert_eq!(
            master_config("mysql://u:p@h").unwrap().url,
            "jdbc:mysql://h"
        );
        assert!(master_config("sqlite://x.db").is_none());
        assert!(master_config("not a url").is_none());
        assert_eq!(
            jdbc_to_driver_url(
                "jdbc:mysql://127.0.0.1:3306/yudao?useSSL=false&serverTimezone=Asia/Shanghai",
                "ro ot",
                "p@ss"
            )
            .as_deref(),
            Some("mysql://ro%20ot:p%40ss@127.0.0.1:3306/yudao")
        );
        assert_eq!(
            jdbc_to_driver_url("jdbc:postgresql://127.0.0.1:5432/yudao", "a", "b").as_deref(),
            Some("postgres://a:b@127.0.0.1:5432/yudao")
        );
        assert_eq!(
            jdbc_to_driver_url(
                "jdbc:postgresql://[::1]:5432/yudao?sslmode=require&currentSchema=my schema&ApplicationName=x",
                "a",
                "b"
            )
            .as_deref(),
            Some(
                "postgres://a:b@[::1]:5432/yudao?sslmode=require&options=%2Dc%20search%5Fpath%3Dmy%5C%20schema"
            )
        );
        assert_eq!(
            jdbc_to_driver_url("jdbc:oracle:thin:@127.0.0.1:1521/x", "a", "b"),
            None
        );
        assert_eq!(jdbc_to_driver_url("jdbc:postgresql://", "a", "b"), None);
    }
}
