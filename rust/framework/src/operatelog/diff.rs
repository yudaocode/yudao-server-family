//! 字段差异与文案，对应 Java `@DiffLogField` 与 mzt-biz-log 的默认模板。

enum Entry {
    Scalar {
        old: Option<String>,
        new: Option<String>,
        old_shown: String,
        new_shown: String,
    },
    Set {
        added: Vec<String>,
        removed: Vec<String>,
    },
}

/// 字段差异的收集器。
#[derive(Default)]
pub struct Diff {
    entries: Vec<(&'static str, &'static str, Entry)>,
}

impl Diff {
    pub fn new() -> Self {
        Self::default()
    }

    /// 普通字段：`old`/`new` 是原始值（用于比较），按原样显示。
    pub fn scalar(
        &mut self,
        property: &'static str,
        name: &'static str,
        old: Option<String>,
        new: Option<String>,
    ) -> &mut Self {
        let old_shown = old.clone().unwrap_or_default();
        let new_shown = new.clone().unwrap_or_default();
        self.scalar_shown(property, name, old, new, old_shown, new_shown)
    }

    /// 带解析函数的字段（如部门编号显示为部门名）：比较原始值，显示解析后的值。
    pub fn scalar_shown(
        &mut self,
        property: &'static str,
        name: &'static str,
        old: Option<String>,
        new: Option<String>,
        old_shown: String,
        new_shown: String,
    ) -> &mut Self {
        self.entries.push((
            property,
            name,
            Entry::Scalar {
                old,
                new,
                old_shown,
                new_shown,
            },
        ));
        self
    }

    /// 集合字段：`added`/`removed` 是已解析的显示值，按集合迭代顺序给出。
    pub fn set(
        &mut self,
        property: &'static str,
        name: &'static str,
        added: Vec<String>,
        removed: Vec<String>,
    ) -> &mut Self {
        self.entries
            .push((property, name, Entry::Set { added, removed }));
        self
    }

    /// 生成差异文案，没有变化时为空串。
    pub fn finish(mut self) -> String {
        self.entries.sort_by(|left, right| left.0.cmp(right.0));
        let mut parts = Vec::new();
        for (_, name, entry) in self.entries {
            match entry {
                Entry::Scalar {
                    old,
                    new,
                    old_shown,
                    new_shown,
                } => match (old, new) {
                    (old, new) if old == new => {}
                    (None, Some(_)) => {
                        parts.push(format!("【{name}】从【空】修改为【{new_shown}】"))
                    }
                    (Some(_), None) => parts.push(format!("删除了【{name}】：【{old_shown}】")),
                    _ => parts.push(format!("【{name}】从【{old_shown}】修改为【{new_shown}】")),
                },
                Entry::Set { added, removed } => match (added.is_empty(), removed.is_empty()) {
                    (true, true) => {}
                    (false, true) => {
                        parts.push(format!("【{name}】添加了【{}】", added.join("，")))
                    }
                    (true, false) => {
                        parts.push(format!("【{name}】删除了【{}】", removed.join("，")))
                    }
                    (false, false) => parts.push(format!(
                        "【{name}】添加了【{}】删除了【{}】",
                        added.join("，"),
                        removed.join("，")
                    )),
                },
            }
        }
        parts.join("；")
    }
}

#[cfg(test)]
mod tests {
    use super::Diff;

    #[test]
    fn templates() {
        let mut diff = Diff::new();
        diff.scalar("nickname", "用户昵称", Some("a".into()), Some("b".into()))
            .scalar("avatar", "用户头像", None, Some("x".into()))
            .scalar("remark", "备注", Some("r".into()), None)
            .scalar("email", "用户邮箱", Some("e".into()), Some("e".into()))
            .set(
                "postIds",
                "岗位",
                vec!["开发".into(), "测试".into()],
                vec!["运维".into()],
            );
        assert_eq!(
            diff.finish(),
            "【用户头像】从【空】修改为【x】；【用户昵称】从【a】修改为【b】；【岗位】添加了【开发，测试】删除了【运维】；删除了【备注】：【r】"
        );
        assert_eq!(Diff::new().finish(), "");
    }
}
