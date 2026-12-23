//! 地区接口与响应 VO，对应 Java `AreaController`。

use serde::Serialize;
use utoipa::ToSchema;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::ip::{self, ID_CHINA};
use yudao_framework::web::RequestParams;
use yudao_framework::{Error, Result};

/// Java `AreaNodeRespVO`：叶子节点的 `children` 是空数组。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct AreaNodeRespVo {
    id: i32,
    name: String,
    #[schema(no_recursion)]
    children: Vec<AreaNodeRespVo>,
}

fn node(id: i32) -> Option<AreaNodeRespVo> {
    let area = ip::area(id)?;
    Some(AreaNodeRespVo {
        id: area.id,
        name: area.name.clone(),
        children: area
            .children
            .iter()
            .filter_map(|child| node(*child))
            .collect(),
    })
}

#[utoipa::path(
    get,
    path = "/admin-api/system/area/tree",
    tag = "管理后台 - 地区",
    summary = "获得地区树",
    responses((status = 200, body = CommonResult<Vec<AreaNodeRespVo>>))
)]
pub(super) async fn get_area_tree() -> Result<CommonResult<Vec<AreaNodeRespVo>>> {
    let china = ip::area(ID_CHINA).ok_or_else(|| Error::internal("获取不到中国"))?;
    Ok(CommonResult::success(Some(
        china.children.iter().filter_map(|id| node(*id)).collect(),
    )))
}

/// Java `AppAreaController#getAreaTree`（`@PermitAll`）：与管理端同一棵树（`AppAreaNodeRespVO` 字段相同）。
#[utoipa::path(
    get,
    path = "/app-api/system/area/tree",
    tag = "用户 App - 地区",
    summary = "获得地区树",
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号")),
    responses((status = 200, body = CommonResult<Vec<AreaNodeRespVo>>))
)]
pub(super) async fn get_app_area_tree() -> Result<CommonResult<Vec<AreaNodeRespVo>>> {
    get_area_tree().await
}

/// IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。
#[utoipa::path(get, path = "/admin-api/system/area/get-by-ip", tag = "管理后台 - 地区", summary = "获得 IP 对应的地区名", params(("ip" = String, Query)), responses((status = 200, body = CommonResult<String>)))]
pub(super) async fn get_area_by_ip(params: RequestParams) -> Result<CommonResult<String>> {
    let ip = params.required("ip")?;
    let id = ip::area_id(&ip).map_err(Error::internal)?;
    let name = ip::area(id)
        .and_then(|area| ip::format(area.id))
        .unwrap_or_else(|| "未知".to_string());
    Ok(CommonResult::success(Some(name)))
}
