//! 地区类型，对应 Java `AreaTypeEnum`，取值逐一对齐 Java。

/// 国家。
pub const COUNTRY: i32 = 1;
/// 省份。
pub const PROVINCE: i32 = 2;
/// 城市。
pub const CITY: i32 = 3;
/// 地区（县、镇、区等）。
pub const DISTRICT: i32 = 4;

/// 全部取值，对应 Java `AreaTypeEnum.ARRAYS`。
pub const ALL: [i32; 4] = [COUNTRY, PROVINCE, CITY, DISTRICT];
