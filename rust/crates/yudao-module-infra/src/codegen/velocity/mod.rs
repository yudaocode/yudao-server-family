//! 代码生成用的 Velocity 模板子集，对应 Java hutool `VelocityEngine`（Velocity 2.4.1，默认配置）。
//!
//! 支持模板里实际用到的语法：`#if/#elseif/#else/#end`、`#foreach`（含 `$foreach.count`）、`#set`、
//! `#parse`、`#macro`、`#break`、`##`/`#* *#` 注释、`#[[...]]#` 原样输出，以及引用、方法调用、
//! 算术、比较与逻辑运算。语义按 Velocity 2.4.1 实测对齐：
//!
//! - `#if` 开启空值检查：null、`false`、空串、空集合、数字 0 为假。
//! - 值为 null 的引用原样输出源码，`$!` 输出空串。
//! - `==` 两边都是数字时按数值比较，类型相同按值比较，类型不同时比较字符串形式；null 只等于 null。
//! - `#set` 右边为 null 时把变量设为 null；宏内 `#set` 非参数变量写到全局。
//! - `#foreach` 结束后循环变量与 `$foreach` 恢复为循环前的值。

mod parser;
mod render;

use std::any::Any;
use std::collections::HashMap;
use std::fmt::Write as _;
use std::rc::Rc;
use std::sync::Arc;

pub(crate) use parser::Template;

/// 模板里的值。对象（表、字段、枚举、帮助类）实现 [`Object`]。
#[derive(Clone)]
pub(crate) enum Value {
    Null,
    Bool(bool),
    Int(i64),
    Str(Rc<str>),
    List(Rc<Vec<Value>>),
    Obj(Rc<dyn Object>),
}

impl Value {
    pub fn str(value: impl AsRef<str>) -> Self {
        Value::Str(Rc::from(value.as_ref()))
    }

    pub fn opt_str(value: Option<&str>) -> Self {
        value.map_or(Value::Null, Value::str)
    }

    pub fn opt_int(value: Option<i64>) -> Self {
        value.map_or(Value::Null, Value::Int)
    }

    pub fn opt_bool(value: Option<bool>) -> Self {
        value.map_or(Value::Null, Value::Bool)
    }

    pub fn list(items: Vec<Value>) -> Self {
        Value::List(Rc::new(items))
    }

    pub fn is_null(&self) -> bool {
        matches!(self, Value::Null)
    }

    /// Velocity `#if` 的真值（开启空值检查）。
    pub fn truthy(&self) -> bool {
        match self {
            Value::Null => false,
            Value::Bool(value) => *value,
            Value::Int(value) => *value != 0,
            Value::Str(value) => !value.is_empty(),
            Value::List(items) => !items.is_empty(),
            Value::Obj(object) => !object.to_java_string().is_empty(),
        }
    }

    /// Java `toString()`。
    pub fn to_java_string(&self) -> String {
        match self {
            Value::Null => "null".into(),
            Value::Bool(value) => value.to_string(),
            Value::Int(value) => value.to_string(),
            Value::Str(value) => value.to_string(),
            Value::List(items) => {
                let mut out = String::from("[");
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push_str(", ");
                    }
                    let _ = write!(out, "{}", item.to_java_string());
                }
                out.push(']');
                out
            }
            Value::Obj(object) => object.to_java_string(),
        }
    }

    /// Java `Object.equals`（类型不同即不等）。
    pub fn java_equals(&self, other: &Value) -> bool {
        match (self, other) {
            (Value::Null, Value::Null) => true,
            (Value::Bool(a), Value::Bool(b)) => a == b,
            (Value::Int(a), Value::Int(b)) => a == b,
            (Value::Str(a), Value::Str(b)) => a == b,
            (Value::List(a), Value::List(b)) => {
                a.len() == b.len() && a.iter().zip(b.iter()).all(|(x, y)| x.java_equals(y))
            }
            (Value::Obj(a), Value::Obj(b)) => same_object(a, b),
            _ => false,
        }
    }

    /// Velocity `==`：数字按数值，同类型按值，不同类型比较字符串形式；null 只等于 null。
    pub fn velocity_equals(&self, other: &Value) -> bool {
        match (self, other) {
            (Value::Null, Value::Null) => true,
            (Value::Null, _) | (_, Value::Null) => false,
            (Value::Int(a), Value::Int(b)) => a == b,
            (Value::Bool(_), Value::Bool(_))
            | (Value::Str(_), Value::Str(_))
            | (Value::List(_), Value::List(_))
            | (Value::Obj(_), Value::Obj(_)) => self.java_equals(other),
            _ => self.to_java_string() == other.to_java_string(),
        }
    }

    pub fn as_obj<T: 'static>(&self) -> Option<&T> {
        match self {
            Value::Obj(object) => object.as_any().downcast_ref::<T>(),
            _ => None,
        }
    }
}

/// 两个对象值是否同一个实例（Java 引用相等）。
pub(crate) fn same_object(a: &Rc<dyn Object>, b: &Rc<dyn Object>) -> bool {
    std::ptr::addr_eq(Rc::as_ptr(a), Rc::as_ptr(b))
}

/// 模板里可访问属性、调用方法的对象。
pub(crate) trait Object {
    /// 属性（JavaBean getter）；没有该属性时返回 `None`。
    fn property(&self, name: &str) -> Option<Value>;

    /// 方法调用；没有该方法时返回 `Ok(None)`，方法抛异常时返回 `Err`。
    fn call(&self, name: &str, args: &[Value]) -> Result<Option<Value>, String> {
        let getter = name
            .strip_prefix("get")
            .or_else(|| name.strip_prefix("is"))
            .filter(|rest| args.is_empty() && !rest.is_empty());
        Ok(getter.and_then(|rest| {
            let mut chars = rest.chars();
            let first = chars.next()?.to_ascii_lowercase();
            self.property(&format!("{first}{}", chars.as_str()))
        }))
    }

    /// Java `toString()`。
    fn to_java_string(&self) -> String;

    fn as_any(&self) -> &dyn Any;
}

/// 已解析的模板集合，按 classpath 路径（如 `codegen/java/dal/do.vm`）查找。
pub(crate) struct Engine {
    templates: HashMap<String, Arc<Template>>,
}

impl Engine {
    /// 解析全部模板；任一模板语法错误时返回错误。
    pub fn new<'a>(sources: impl IntoIterator<Item = (&'a str, &'a str)>) -> Result<Self, String> {
        let mut templates = HashMap::new();
        for (name, text) in sources {
            templates.insert(name.to_owned(), Arc::new(parser::parse(name, text)?));
        }
        Ok(Self { templates })
    }

    pub fn contains(&self, name: &str) -> bool {
        self.templates.contains_key(name)
    }

    /// 用绑定变量渲染模板；每次渲染使用独立的上下文（对应 hutool 每次 render 新建 `VelocityContext`）。
    pub fn render(&self, name: &str, bindings: &HashMap<String, Value>) -> Result<String, String> {
        render::render(self, name, bindings.clone())
    }

    fn template(&self, name: &str) -> Option<&Arc<Template>> {
        self.templates.get(name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn render(text: &str, vars: &[(&str, Value)]) -> String {
        let engine = Engine::new([("t.vm", text)]).unwrap();
        let bindings = vars
            .iter()
            .map(|(k, v)| ((*k).to_owned(), v.clone()))
            .collect();
        engine.render("t.vm", &bindings).unwrap()
    }

    fn ctx() -> Vec<(&'static str, Value)> {
        vec![
            ("t", Value::Bool(true)),
            ("f", Value::Bool(false)),
            ("zero", Value::Int(0)),
            ("one", Value::Int(1)),
            ("s", Value::str("")),
            ("name", Value::str("fooBar")),
            ("index", Value::Int(0)),
            ("nul", Value::Null),
            (
                "list",
                Value::list(vec![Value::str("a"), Value::str("b"), Value::str("c")]),
            ),
            ("empty", Value::list(vec![])),
        ]
    }

    // 以下期望值均来自 Velocity 2.4.1 实际运行结果
    #[test]
    fn gobbling_matches_velocity() {
        let template = "a\n#if($t)\nX\n#end\nb\n#if($t)Z#end\nd\n  #set($x = 1)  \ne\n#if($t) #end\nf\n## comment\ng\n   ## indented comment\nh\nfoo ## trailing\ni\n#if($t)## c\nj\n#end## c2\nk\n#if($t)#end\nl\n#if($t)\n#end   \nm\n  #if($f)\n  #else\n  E\n  #end\nn\n#if($t)#if($t)\nNN\n#end#end\no\n    #if($f)A#else B#end\np\n";
        assert_eq!(
            render(template, &ctx()),
            "a\nX\nb\nZd\ne\nf\ng\n   h\nfoo i\nj\nk\nl\nm\n  E\nn\nNN\no\n Bp\n"
        );
        let template = "#macro(m)M#end\n[a]x #set($a=1)\ny\n[b]x #if($t)\ny\n#end\nz\n[c]\n#if($t)\nfoo #end\nz\n[d]x #if($f)a#else\nb#end\nz\n[e]x #foreach($i in $list)$i#end\nz\n[f]\n#foreach($i in $list)$i#end\nz\n[g]x #m()\ny\n#m()\ny\n  #m()  \ny\n[j]\n#if($t)a#end #if($t)b#end\nz\n[k]x #if($t)\n  #if($t)\n  in\n  #end\n#end\nz\n[l]x #if($f)\nA\n#elseif($t)\nB\n#end\nz\n[m]\n#if($t)A #else B #end\nz\n[n]\n  text #if($t)\n  in\n  #end\nz\n";
        assert_eq!(
            render(template, &ctx()),
            "[a]x \ny\n[b]x y\n\nz\n[c]\nfoo z\n[d]x b\nz\n[e]x abc\nz\n[f]\nabcz\n[g]x M\ny\nMy\nMy\n[j]\na b\nz\n[k]x   in\n\nz\n[l]x B\n\nz\n[m]\nA z\n[n]\n  text   in\n\nz\n"
        );
        let template = "#macro(tpl $a)\n  @X($a)#if($a == \"1\") one#end\n\n#end\n[\n#tpl(\"1\")\n#tpl(\"2\")\n]\n[\n    #tpl(\"3\")\n]\n";
        assert_eq!(
            render(template, &ctx()),
            "[\n  @X(1) one\n\n  @X(2)\n\n]\n[\n  @X(3)\n\n]\n"
        );
    }

    #[test]
    fn semantics_match_velocity() {
        assert_eq!(
            render(
                "#set($x = 5)\n#set($x = $nul)\n[$x]\n#set($y = $undefinedThing)\n[$!y][$y]\n",
                &ctx()
            ),
            "[$x]\n[][$y]\n"
        );
        assert_eq!(
            render(
                "#if($zero)Z0#end|#if($one)Z1#end|#if($s)S#end|#if($empty)E#end|#if($list)L#end|#if($f)F#end|#if($nul)N#end|#if(!$nul)NN#end|#if($undef)U#end",
                &ctx()
            ),
            "|Z1|||L|||NN|"
        );
        assert_eq!(
            render(
                "#if($one == \"1\")A#end|#if($t == \"true\")B#end|#if($nul == \"\")D#end|#if($undef == $nul)E#end|#if($one != \"1\")F#end|#if($s == $nul)H#end",
                &ctx()
            ),
            "A|B||E||"
        );
        assert_eq!(
            render(
                "#macro(m $p)\n#set($g = \"inmacro\")\n  body $p $q\n#end\n#set($q = \"Q\")\n#m(\"A\")\n  #m(\"B\")\nafter $g\nx#m(\"C\")y\n",
                &ctx()
            ),
            "  body A Q\n  body B Q\nafter inmacro\nx  body C Q\ny\n"
        );
        assert_eq!(
            render(
                "#set($item = \"orig\")\n#foreach($item in $list)\n$foreach.count:$item#if($foreach.hasNext),#end\n#if($item == \"b\")\n#break\n#end\n#end\nafter=$item count=$foreach.count\n#foreach($n in [1..3])$n#end\n",
                &ctx()
            ),
            "1:a,\n2:b,\nafter=orig count=$foreach.count\n123"
        );
        assert_eq!(
            render(
                "#set($a = $one + 1)$a|#set($b = \"x\" + $one)$b|#set($c = 7 / 2)$c|#set($d = $one - 1)$d|#set($e = \"$name-$one\")$e|#set($l = [\"a\", \"b\"])$l.size()|$l.get(0)|#set($m = $list.contains(\"a\"))$m",
                &ctx()
            ),
            "2|x1|3|0|fooBar-1|2|a|true"
        );
        assert_eq!(
            render(
                "x #default=\"scope\" #actions #endfoo #fff #409EFF this.#[[$]]#emit #* block *# y\n#if($t)a#{else}b#end\n#if($f)a#{else}b#end\n",
                &ctx()
            ),
            "x #default=\"scope\" #actions #endfoo #fff #409EFF this.$emit  y\nab"
        );
        assert_eq!(
            render(
                "${$index}|$refs[0]|${ids.join(\",\")}|$list[1]|$name.substring(0,1).toUpperCase()|$name.foo|$name.foo()|$!name.foo|${name}x|$name.|$1|$.x|${undef.a.b(\"x\", 2)}|$name-x|$name()|${name}.ab|$name.length()",
                &ctx()
            ),
            "${$index}|$refs[0]|${ids.join(\",\")}|b|F|$name.foo|$name.foo()||fooBarx|fooBar.|$1|$.x|${undef.a.b(\"x\", 2)}|fooBar-x|fooBar()|fooBar.ab|6"
        );
        assert_eq!(
            render(
                "1[{$name}]\n3[x${$name}y]\n5[$${name}]\n7[${${name}]\n8[$name$name]\n9[${${name}.x}]\n11[$!{name}|$!name|$!{undef}x]\n13[#[[${]]#x#[[}]]#]\n",
                &ctx()
            ),
            "1[{fooBar}]\n3[x${$name}y]\n5[$fooBar]\n7[${fooBar]\n8[fooBarfooBar]\n9[${fooBar.x}]\n11[fooBar|fooBar|x]\n13[${x}]\n"
        );
        assert_eq!(
            render(
                "#set($s1 = \"a$name\")$s1|#set($s2 = 'a$name')$s2|#set($s3 = \"#if($t)yes#end\")$s3|#set($s4=\"\")[$s4]|\"$!nul\"|#if(\"$!undef\" == \"\")EMPTY#end",
                &ctx()
            ),
            "afooBar|a$name|yes|[]|\"\"|EMPTY"
        );
    }
}
