//! 地区与 IP，对应 Java `module.system.controller.admin.ip.AreaController`（模块名取 Java 的 `ip` 包）。数据来自
//! `yudao_framework::ip`。

use axum::Router;
use axum::routing::get;
use serde::Serialize;
use utoipa::ToSchema;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::ip::{self, ID_CHINA};
use yudao_framework::security::Access;
use yudao_framework::web::RequestParams;
use yudao_framework::{Error, Result};

use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/system/area/tree", get(get_area_tree))
            .route("/system/area/get-by-ip", get(get_area_by_ip)),
    )
}

/// Java `AreaNodeRespVO`：叶子节点的 `children` 是空数组。
#[derive(Debug, Serialize, ToSchema)]
struct AreaNodeRespVo {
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
    summary = "获得地区树"
)]
async fn get_area_tree() -> Result<CommonResult<Vec<AreaNodeRespVo>>> {
    let china = ip::area(ID_CHINA).ok_or_else(|| Error::internal("获取不到中国"))?;
    Ok(CommonResult::success(Some(
        china.children.iter().filter_map(|id| node(*id)).collect(),
    )))
}

/// IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。
#[utoipa::path(get, path = "/admin-api/system/area/get-by-ip", tag = "管理后台 - 地区", summary = "获得 IP 对应的地区名", params(("ip" = String, Query)))]
async fn get_area_by_ip(params: RequestParams) -> Result<CommonResult<String>> {
    let ip = params.required("ip")?;
    let id = ip::area_id(&ip).map_err(Error::internal)?;
    let name = ip::area(id)
        .and_then(|area| ip::format(area.id))
        .unwrap_or_else(|| "未知".to_string());
    Ok(CommonResult::success(Some(name)))
}
