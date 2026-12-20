//! 地区与 IP 归属地，对应 Java `yudao-spring-boot-starter-biz-ip` 的 `AreaUtils`、`IPUtils`。
//!
//! 数据随程序打包：`resources/ip/area.csv`（地区树）与 `resources/ip/ip2region.xdb`（ip2region v2 格式，
//! 只含 IPv4，区域字段是地区编号），均原样取自 Java 基线。首次使用时加载。

mod area;
pub mod area_type;
mod search;

pub use area::{Area, ID_CHINA, ID_GLOBAL, area, format};
pub use search::{area_id, check_ip, search};
