//! 地区与 IP 归属地，对应 Java `yudao-spring-boot-starter-biz-ip` 的 `AreaUtils`、`IPUtils`。
//!
//! 数据随程序打包：`resources/ip/area.csv`（地区树）与 `resources/ip/ip2region.xdb`（ip2region v2 格式，
//! 只含 IPv4，区域字段是地区编号），均原样取自 Java 基线。首次使用时加载。

use std::collections::HashMap;
use std::sync::LazyLock;

use crate::common::util::str::trim_space_and_c0_controls;

/// 全球，对应 Java `Area.ID_GLOBAL`。
pub const ID_GLOBAL: i32 = 0;
/// 中国，对应 Java `Area.ID_CHINA`。
pub const ID_CHINA: i32 = 1;
/// Java `AreaTypeEnum` 的取值个数（国家、省份、城市、地区），`format` 用它防止死循环。
const AREA_TYPE_COUNT: usize = 4;

/// 一个地区节点。
#[derive(Debug)]
pub struct Area {
    pub id: i32,
    pub name: String,
    pub r#type: i32,
    pub parent: Option<i32>,
    pub children: Vec<i32>,
}

struct Areas(HashMap<i32, Area>);

static AREAS: LazyLock<Areas> = LazyLock::new(|| {
    let mut areas = HashMap::new();
    areas.insert(
        ID_GLOBAL,
        Area {
            id: ID_GLOBAL,
            name: "全球".into(),
            r#type: 0,
            parent: None,
            children: Vec::new(),
        },
    );
    let rows: Vec<(i32, i32)> = include_str!("../resources/ip/area.csv")
        .lines()
        .skip(1)
        .filter(|line| !line.trim().is_empty())
        .map(|line| {
            let fields: Vec<&str> = line.trim_end_matches('\r').split(',').collect();
            let id: i32 = fields[0].parse().expect("area.csv 的编号是整数");
            let r#type: i32 = fields[2].parse().expect("area.csv 的类型是整数");
            let parent: i32 = fields[3].parse().expect("area.csv 的父编号是整数");
            areas.insert(
                id,
                Area {
                    id,
                    name: fields[1].to_string(),
                    r#type,
                    parent: None,
                    children: Vec::new(),
                },
            );
            (id, parent)
        })
        .collect();
    // 第二遍按 CSV 顺序建立父子关系
    for (id, parent) in rows {
        assert_ne!(id, parent, "area.csv：父子节点相同");
        areas.get_mut(&id).expect("刚插入的地区").parent = Some(parent);
        areas
            .get_mut(&parent)
            .expect("area.csv 的父节点存在")
            .children
            .push(id);
    }
    Areas(areas)
});

/// 对应 `AreaUtils#getArea`。
pub fn area(id: i32) -> Option<&'static Area> {
    AREAS.0.get(&id)
}

/// 对应 `AreaUtils#format(id)`：自下而上用空格连接名称，遇到全球或中国停止；地区不存在时为 `None`。
pub fn format(id: i32) -> Option<String> {
    let mut current = area(id)?;
    let mut names = vec![current.name.as_str()];
    for _ in 1..AREA_TYPE_COUNT {
        match current.parent.and_then(area) {
            Some(parent) if parent.id != ID_GLOBAL && parent.id != ID_CHINA => {
                names.push(parent.name.as_str());
                current = parent;
            }
            _ => break,
        }
    }
    names.reverse();
    Some(names.join(" "))
}

// ========== ip2region v2 XDB ==========

const HEADER_LENGTH: usize = 256;
const VECTOR_INDEX_COLS: usize = 256;
const VECTOR_INDEX_SIZE: usize = 8;
const SEGMENT_INDEX_SIZE: usize = 14;

static XDB: &[u8] = include_bytes!("../resources/ip/ip2region.xdb");

fn u32_at(offset: usize) -> u32 {
    u32::from_le_bytes(XDB[offset..offset + 4].try_into().expect("4 字节"))
}

fn u16_at(offset: usize) -> u16 {
    u16::from_le_bytes(XDB[offset..offset + 2].try_into().expect("2 字节"))
}

/// JDK 17 `Character.digit(char, 10)` 认可的 BMP 十进制数字：每段 10 个连续码点，此处是各段 `0` 的码点
/// （JDK 17、21 逐个枚举结果一致）。
const JAVA_DIGIT_ZEROS: [u32; 37] = [
    0x0030, 0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6,
    0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80,
    0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0,
    0xFF10,
];

/// 对应 JDK 17 `Integer.parseInt(s, 10)`：可带一个 `+`/`-`，数字含上表的 BMP 十进制数字（BMP 外字符在 Java
/// 里是代理对，必不合法），超出 `int` 范围失败。
fn parse_java_int(s: &str) -> Option<i32> {
    let (negative, digits) = match s.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, s.strip_prefix('+').unwrap_or(s)),
    };
    if digits.is_empty() {
        return None;
    }
    // 与 Java 一样按负数累加，`Integer.MIN_VALUE` 才不会溢出
    let mut value: i32 = 0;
    for c in digits.chars() {
        let c = u32::from(c);
        let zero = JAVA_DIGIT_ZEROS
            .iter()
            .find(|zero| (**zero..**zero + 10).contains(&c))?;
        value = value.checked_mul(10)?.checked_sub((c - zero) as i32)?;
    }
    if negative {
        Some(value)
    } else {
        value.checked_neg()
    }
}

/// 对应 ip2region 2.7.0 `Searcher.checkIP`：按 `.` 拆成 4 段（Java `split` 丢弃末尾空串），
/// 每段按 `Integer.parseInt` 解析且不大于 255（负数不拦截，按 Java `long` 移位后截低 32 位）。
/// 失败返回 Java 抛出的异常文案。
pub fn check_ip(ip: &str) -> Result<u32, String> {
    let mut parts: Vec<&str> = ip.split('.').collect();
    while parts.last().is_some_and(|part| part.is_empty()) {
        parts.pop();
    }
    if parts.len() != 4 {
        return Err(format!("invalid ip address `{ip}`"));
    }
    let mut value: i64 = 0;
    for (index, part) in parts.iter().enumerate() {
        let number = parse_java_int(part).ok_or_else(|| format!("For input string: \"{part}\""))?;
        if number > 255 {
            return Err(format!("ip part `{part}` should be less then 256"));
        }
        value |= i64::from(number) << (24 - 8 * index);
    }
    Ok((value & 0xFFFF_FFFF) as u32)
}

/// 对应 `Searcher.search(long)`：找不到时为 `None`。
pub fn search(ip: u32) -> Option<&'static str> {
    let il0 = (ip >> 24) as usize & 0xFF;
    let il1 = (ip >> 16) as usize & 0xFF;
    let index =
        HEADER_LENGTH + il0 * VECTOR_INDEX_COLS * VECTOR_INDEX_SIZE + il1 * VECTOR_INDEX_SIZE;
    let start = u32_at(index) as usize;
    let end = u32_at(index + 4) as usize;
    if end < start {
        return None;
    }
    let (mut low, mut high) = (0usize, (end - start) / SEGMENT_INDEX_SIZE);
    while low <= high {
        let middle = (low + high) / 2;
        let offset = start + middle * SEGMENT_INDEX_SIZE;
        let start_ip = u32_at(offset);
        let end_ip = u32_at(offset + 4);
        if ip < start_ip {
            if middle == 0 {
                return None;
            }
            high = middle - 1;
        } else if ip > end_ip {
            low = middle + 1;
        } else {
            let length = u16_at(offset + 8) as usize;
            let pointer = u32_at(offset + 10) as usize;
            return std::str::from_utf8(&XDB[pointer..pointer + length]).ok();
        }
    }
    None
}

/// 对应 `IPUtils#getAreaId(String)`：按 Java `String.trim` 只去掉首尾不大于 U+0020 的字符后查询
/// （U+00A0、U+2003 等 Unicode 空白保留），区域字段按整数解析。
/// IP 不合法、查不到或区域不是整数时，返回 Java 对应异常的文案（Java 落入系统异常）。
pub fn area_id(ip: &str) -> Result<i32, String> {
    let ip = trim_space_and_c0_controls(ip);
    let region =
        search(check_ip(ip)?).ok_or_else(|| "Cannot parse null string: null".to_string())?;
    parse_java_int(region).ok_or_else(|| format!("For input string: \"{region}\""))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn area_tree_and_format() {
        let china = area(ID_CHINA).unwrap();
        assert_eq!(china.name, "中国");
        assert_eq!(china.children.len(), 34);
        // 上海市（省级）/ 上海市 / 浦东新区
        let pudong = area(310115).unwrap();
        assert_eq!(pudong.name, "浦东新区");
        assert_eq!(format(310115).as_deref(), Some("上海市 上海市 浦东新区"));
        assert_eq!(format(ID_CHINA).as_deref(), Some("中国"));
        assert_eq!(format(-5), None);
    }

    #[test]
    fn ip_lookup() {
        assert_eq!(check_ip("1.2.3.4."), Ok(0x0102_0304));
        assert!(check_ip("1.2.3").is_err());
        assert!(check_ip("1.2.3.256").is_err());
        assert!(check_ip("a.b.c.d").is_err());
        // 上海浦东的公网段（与 Java IPUtilsTest 同一样本）
        let id = area_id("114.114.114.114").unwrap();
        assert!(area(id).is_some(), "{id}");
        assert_eq!(
            area_id(" 127.0.0.1 ").map(|id| area(id).is_some()),
            Ok(true)
        );
    }

    /// 期望值取自 JDK 17 + ip2region 2.7.0 对同一 XDB 的实跑结果。
    #[test]
    fn area_id_matches_java_input_handling() {
        // 普通 IPv4 防回归
        assert_eq!(area_id("1.2.3.4"), Ok(166));
        assert_eq!(area_id("114.114.114.114"), Ok(320100));
        assert_eq!(area_id("127.0.0.1"), Ok(0));
        assert_eq!(area_id("255.255.255.255"), Ok(0));
        assert_eq!(area_id("001.002.003.004"), Ok(166));
        assert_eq!(area_id("\t1.2.3.4\n"), Ok(166));
        assert_eq!(area_id("\u{0}1.2.3.4\u{1f}"), Ok(166));
        // Java `String.trim` 不去 Unicode 空白
        assert_eq!(
            area_id("\u{a0}127.0.0.1\u{a0}"),
            Err("For input string: \"\u{a0}127\"".to_string())
        );
        assert_eq!(
            area_id("\u{2003}127.0.0.1\u{2003}"),
            Err("For input string: \"\u{2003}127\"".to_string())
        );
        assert_eq!(
            area_id("1.2.3.4\u{2003}"),
            Err("For input string: \"4\u{2003}\"".to_string())
        );
        // Java `Integer.parseInt` 接受 BMP 十进制数字
        assert_eq!(area_id("١.٢.٣.٤"), Ok(166));
        assert_eq!(area_id("１.２.３.４"), Ok(166));
        assert_eq!(area_id("1.٢.３.4"), Ok(166));
        assert_eq!(area_id("꩙.꯹.꧑.꘡"), Ok(166));
        assert_eq!(area_id("２５５.２５５.２５５.２５５"), Ok(0));
        assert_eq!(
            area_id("1.2.3.２５６"),
            Err("ip part `２５６` should be less then 256".to_string())
        );
        // 非 Nd 数字、BMP 外数字、全角符号仍拒绝
        for ip in ["¹.2.3.4", "Ⅰ.2.3.4", "𝟏.2.3.4", "＋1.2.3.4", "᧚.2.3.4"] {
            assert!(area_id(ip).is_err(), "{ip}");
        }
        // 符号与溢出：负数不拦截，超出 int 报 NumberFormatException 文案
        assert_eq!(area_id("+1.2.3.4"), Ok(166));
        assert_eq!(area_id("1.2.3.-0"), Ok(166));
        assert_eq!(area_id("-1.2.3.4"), Ok(0));
        assert_eq!(area_id("1.2.3.-2147483648"), Ok(166));
        assert_eq!(
            area_id("1.2.3.2147483647"),
            Err("ip part `2147483647` should be less then 256".to_string())
        );
        assert_eq!(
            area_id("1.2.3.2147483648"),
            Err("For input string: \"2147483648\"".to_string())
        );
        assert_eq!(
            area_id("1.2.3.-2147483649"),
            Err("For input string: \"-2147483649\"".to_string())
        );
        for part in ["+", "-", "+-1", "--1"] {
            assert_eq!(
                area_id(&format!("1.2.3.{part}")),
                Err(format!("For input string: \"{part}\""))
            );
        }
        // 尾点与 IPv6
        assert_eq!(area_id("127.0.0.1..."), Ok(0));
        assert_eq!(area_id("::1"), Err("invalid ip address `::1`".to_string()));
        assert_eq!(
            area_id("::ffff:127.0.0.1"),
            Err("For input string: \"::ffff:127\"".to_string())
        );
        assert_eq!(area_id("   "), Err("invalid ip address ``".to_string()));
    }
}
