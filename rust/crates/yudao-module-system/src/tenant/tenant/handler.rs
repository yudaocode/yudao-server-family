use axum::Router;
use axum::extract::State;
use axum::routing::get;
use sea_orm::DatabaseConnection;
use yudao_framework::Result;
use yudao_framework::json::JsonLong;
use yudao_framework::web::{CommonResult, RequestParams};

use super::service::TenantService;

pub(crate) fn admin_router(db: DatabaseConnection) -> Router {
    permit_all_router().with_state(TenantService::new(db))
}

/// 免登录（Java `@PermitAll`）且忽略租户（Java `@TenantIgnore`）的接口。
///
/// 接入认证与租户过滤层时，这组路由要保持免登录、不要求 `tenant-id` 请求头。
fn permit_all_router() -> Router<TenantService> {
    Router::new().route("/system/tenant/get-id-by-name", get(get_tenant_id_by_name))
}

/// 使用租户名，获得租户编号。
///
/// Java：`TenantController#getTenantIdByName`，`@PermitAll`、`@TenantIgnore`。
/// 租户不存在时 `data` 为 `null`。
#[utoipa::path(
    get,
    path = "/admin-api/system/tenant/get-id-by-name",
    tag = "管理后台 - 租户",
    summary = "使用租户名，获得租户编号",
    description = "登录界面，根据用户的租户名，获得租户编号",
    params(("name" = String, Query, description = "租户名", example = "1024")),
    responses((status = 200, description = "CommonResult<Long>"))
)]
async fn get_tenant_id_by_name(
    State(service): State<TenantService>,
    params: RequestParams,
) -> Result<CommonResult<JsonLong>> {
    let name = params.required("name")?;
    let tenant = service.get_tenant_by_name(&name).await?;
    Ok(CommonResult::success(
        tenant.map(|tenant| JsonLong(tenant.id)),
    ))
}

#[cfg(test)]
mod tests {
    use utoipa::OpenApi;

    #[derive(OpenApi)]
    #[openapi(paths(super::get_tenant_id_by_name))]
    struct ApiDoc;

    /// 路径、方法和参数位置与 Java `TenantController#getTenantIdByName` 一致。
    #[test]
    fn openapi_matches_java_mapping() {
        let openapi = serde_json::to_value(ApiDoc::openapi()).unwrap();
        let item = &openapi["paths"]["/admin-api/system/tenant/get-id-by-name"];
        let methods: Vec<_> = item.as_object().unwrap().keys().collect();
        assert_eq!(methods, ["get"]);
        let params = item["get"]["parameters"].as_array().unwrap();
        assert_eq!(params.len(), 1);
        assert_eq!(params[0]["name"], "name");
        assert_eq!(params[0]["in"], "query");
        assert_eq!(params[0]["required"], true);
    }
}
