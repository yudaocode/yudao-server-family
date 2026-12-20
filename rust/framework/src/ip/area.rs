//! 地区树，对应 Java `AreaUtils`；数据来自 `resources/ip/area.csv`。

use std::collections::HashMap;
use std::sync::LazyLock;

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
    let rows: Vec<(i32, i32)> = include_str!("../../resources/ip/area.csv")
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
}
