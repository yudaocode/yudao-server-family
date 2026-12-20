//! 模板集合与语法树求值。

use std::any::Any;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::Arc;

use super::builtins::{Object, RenderResult, Value, call, index_value, property};
use super::parser::{BinOp, Expr, Macro, Node, Part, Reference, Template, parse};

/// 已解析的模板集合，按 classpath 路径（如 `codegen/java/dal/do.vm`）查找。
pub(crate) struct Engine {
    templates: HashMap<String, Arc<Template>>,
}

impl Engine {
    /// 解析全部模板；任一模板语法错误时返回错误。
    pub fn new<'a>(sources: impl IntoIterator<Item = (&'a str, &'a str)>) -> Result<Self, String> {
        let mut templates = HashMap::new();
        for (name, text) in sources {
            templates.insert(name.to_owned(), Arc::new(parse(name, text)?));
        }
        Ok(Self { templates })
    }

    pub fn contains(&self, name: &str) -> bool {
        self.templates.contains_key(name)
    }

    /// 用绑定变量渲染模板；每次渲染使用独立的上下文（对应 hutool 每次 render 新建 `VelocityContext`）。
    pub fn render(&self, name: &str, bindings: &HashMap<String, Value>) -> Result<String, String> {
        render(self, name, bindings.clone())
    }

    fn template(&self, name: &str) -> Option<&Arc<Template>> {
        self.templates.get(name)
    }
}

/// 控制流：`#break` 跳出最近的 `#foreach`、宏或模板。
enum Flow {
    Normal,
    Break,
}

struct Renderer<'a> {
    engine: &'a Engine,
    globals: HashMap<String, Value>,
    /// 宏参数帧（栈顶是当前宏）。
    frames: Vec<HashMap<String, Value>>,
    /// 正在渲染的模板（查找宏用），栈顶是当前模板。
    templates: Vec<Arc<Template>>,
    depth: usize,
}

/// 嵌套深度上限（宏递归、`#parse` 循环），超出时报错而不是栈溢出。
const MAX_DEPTH: usize = 64;

fn render(engine: &Engine, name: &str, globals: HashMap<String, Value>) -> RenderResult<String> {
    let template = engine
        .template(name)
        .cloned()
        .ok_or_else(|| format!("模板不存在：{name}"))?;
    let mut renderer = Renderer {
        engine,
        globals,
        frames: Vec::new(),
        templates: vec![template.clone()],
        depth: 0,
    };
    let mut out = String::new();
    renderer.nodes(&template.nodes, &mut out)?;
    Ok(out)
}

/// `$foreach` 对象，对应 Velocity `ForeachScope`。
struct ForeachScope {
    index: usize,
    len: usize,
}

impl Object for ForeachScope {
    fn property(&self, name: &str) -> Option<Value> {
        Some(match name {
            "index" => Value::Int(self.index as i64),
            "count" => Value::Int(self.index as i64 + 1),
            "hasNext" => Value::Bool(self.index + 1 < self.len),
            "first" => Value::Bool(self.index == 0),
            "last" => Value::Bool(self.index + 1 == self.len),
            _ => return None,
        })
    }

    fn call(&self, name: &str, args: &[Value]) -> Result<Option<Value>, String> {
        if args.is_empty() && name == "hasNext" {
            return Ok(self.property("hasNext"));
        }
        let getter = match name {
            "getIndex" => "index",
            "getCount" => "count",
            "isFirst" => "first",
            "isLast" => "last",
            _ => return Ok(None),
        };
        Ok(self.property(getter))
    }

    fn to_java_string(&self) -> String {
        "foreach".into()
    }

    fn as_any(&self) -> &dyn Any {
        self
    }
}

impl Renderer<'_> {
    fn lookup(&self, name: &str) -> Value {
        for frame in self.frames.iter().rev() {
            if let Some(value) = frame.get(name) {
                return value.clone();
            }
        }
        self.globals.get(name).cloned().unwrap_or(Value::Null)
    }

    /// 写变量：宏参数写回所在帧，其余写全局；null 表示移除。
    fn assign(&mut self, name: &str, value: Value) {
        for frame in self.frames.iter_mut().rev() {
            if frame.contains_key(name) {
                frame.insert(name.to_owned(), value);
                return;
            }
        }
        if value.is_null() {
            self.globals.remove(name);
        } else {
            self.globals.insert(name.to_owned(), value);
        }
    }

    fn nodes(&mut self, nodes: &[Node], out: &mut String) -> RenderResult<Flow> {
        for node in nodes {
            if let Flow::Break = self.node(node, out)? {
                return Ok(Flow::Break);
            }
        }
        Ok(Flow::Normal)
    }

    fn node(&mut self, node: &Node, out: &mut String) -> RenderResult<Flow> {
        match node {
            Node::Text(text) => out.push_str(text),
            Node::Ref(reference) => {
                let value = self.reference(reference)?;
                if value.is_null() {
                    if !reference.silent {
                        out.push_str(&reference.source);
                    }
                } else {
                    out.push_str(&value.to_java_string());
                }
            }
            Node::If {
                branches,
                otherwise,
            } => {
                for (cond, body) in branches {
                    if self.expr(cond)?.truthy() {
                        return self.nodes(body, out);
                    }
                }
                if let Some(body) = otherwise {
                    return self.nodes(body, out);
                }
            }
            Node::Foreach {
                var,
                iterable,
                body,
            } => self.foreach(var, iterable, body, out)?,
            Node::Set { var, value } => {
                let value = self.expr(value)?;
                self.assign(var, value);
            }
            Node::Parse(path) => {
                let path = self.expr(path)?.to_java_string();
                let template = self
                    .engine
                    .template(&path)
                    .cloned()
                    .ok_or_else(|| format!("#parse 的模板不存在：{path}"))?;
                self.enter()?;
                self.templates.push(template.clone());
                let result = self.nodes(&template.nodes, out);
                self.templates.pop();
                self.depth -= 1;
                result?;
            }
            Node::Call { name, args, source } => self.call_macro(name, args, source, out)?,
            Node::Break => return Ok(Flow::Break),
        }
        Ok(Flow::Normal)
    }

    fn enter(&mut self) -> RenderResult<()> {
        self.depth += 1;
        if self.depth > MAX_DEPTH {
            return Err("模板嵌套过深".into());
        }
        Ok(())
    }

    fn foreach(
        &mut self,
        var: &str,
        iterable: &Expr,
        body: &[Node],
        out: &mut String,
    ) -> RenderResult<()> {
        let items: Vec<Value> = match self.expr(iterable)? {
            Value::Null => return Ok(()),
            Value::List(items) => items.as_ref().clone(),
            other => return Err(format!("#foreach 不能遍历 {}", other.to_java_string())),
        };
        let saved_var = self.lookup(var);
        let saved_scope = self.lookup("foreach");
        let len = items.len();
        for (index, item) in items.into_iter().enumerate() {
            self.assign(var, item);
            self.assign("foreach", Value::Obj(Rc::new(ForeachScope { index, len })));
            if let Flow::Break = self.nodes(body, out)? {
                break;
            }
        }
        self.assign(var, saved_var);
        self.assign("foreach", saved_scope);
        Ok(())
    }

    /// 宏按当前模板、外层模板（`#parse` 的调用方）的顺序查找。
    fn find_macro(&self, name: &str) -> Option<Arc<Template>> {
        self.templates
            .iter()
            .rev()
            .find(|template| template.macros.contains_key(name))
            .cloned()
    }

    fn call_macro(
        &mut self,
        name: &str,
        args: &[Expr],
        source: &str,
        out: &mut String,
    ) -> RenderResult<()> {
        let Some(owner) = self.find_macro(name) else {
            out.push_str(source);
            return Ok(());
        };
        let definition: &Macro = &owner.macros[name];
        let mut frame = HashMap::new();
        for (index, param) in definition.params.iter().enumerate() {
            let value = match args.get(index) {
                Some(arg) => self.expr(arg)?,
                None => Value::Null,
            };
            frame.insert(param.clone(), value);
        }
        self.enter()?;
        self.frames.push(frame);
        let result = self.nodes(&definition.body, out);
        self.frames.pop();
        self.depth -= 1;
        result.map(|_| ())
    }

    fn reference(&mut self, reference: &Reference) -> RenderResult<Value> {
        let mut value = self.lookup(&reference.root);
        for part in &reference.parts {
            if value.is_null() {
                break;
            }
            value = match part {
                Part::Prop(name) => property(&value, name),
                Part::Method(name, args) => {
                    let args = args
                        .iter()
                        .map(|arg| self.expr(arg))
                        .collect::<RenderResult<Vec<_>>>()?;
                    call(&value, name, &args)?
                }
                Part::Index(index) => {
                    let index = self.expr(index)?;
                    index_value(&value, &index)?
                }
            };
        }
        if let Some(alternate) = &reference.alternate
            && !value.truthy()
        {
            return self.expr(alternate);
        }
        Ok(value)
    }

    fn expr(&mut self, expr: &Expr) -> RenderResult<Value> {
        Ok(match expr {
            Expr::Ref(reference) => self.reference(reference)?,
            Expr::Str(value) => Value::str(value),
            Expr::Interp(nodes) => {
                let mut out = String::new();
                self.nodes(nodes, &mut out)?;
                Value::str(out)
            }
            Expr::Int(value) => Value::Int(*value),
            Expr::Bool(value) => Value::Bool(*value),
            Expr::List(items) => Value::list(
                items
                    .iter()
                    .map(|item| self.expr(item))
                    .collect::<RenderResult<Vec<_>>>()?,
            ),
            Expr::Range(first, last) => {
                let (Value::Int(first), Value::Int(last)) = (self.expr(first)?, self.expr(last)?)
                else {
                    return Ok(Value::Null);
                };
                let items: Vec<Value> = if first <= last {
                    (first..=last).map(Value::Int).collect()
                } else {
                    (last..=first).rev().map(Value::Int).collect()
                };
                Value::list(items)
            }
            Expr::Map => return Err("模板不支持映射字面量".into()),
            Expr::Not(inner) => Value::Bool(!self.expr(inner)?.truthy()),
            Expr::Neg(inner) => match self.expr(inner)? {
                Value::Int(value) => Value::Int(-value),
                _ => Value::Null,
            },
            Expr::Bin(op, left, right) => self.binary(*op, left, right)?,
        })
    }

    fn binary(&mut self, op: BinOp, left: &Expr, right: &Expr) -> RenderResult<Value> {
        match op {
            BinOp::Or => {
                if self.expr(left)?.truthy() {
                    return Ok(Value::Bool(true));
                }
                return Ok(Value::Bool(self.expr(right)?.truthy()));
            }
            BinOp::And => {
                if !self.expr(left)?.truthy() {
                    return Ok(Value::Bool(false));
                }
                return Ok(Value::Bool(self.expr(right)?.truthy()));
            }
            _ => {}
        }
        let (a, b) = (self.expr(left)?, self.expr(right)?);
        Ok(match op {
            BinOp::Eq => Value::Bool(a.velocity_equals(&b)),
            BinOp::Ne => Value::Bool(!a.velocity_equals(&b)),
            BinOp::Lt | BinOp::Le | BinOp::Gt | BinOp::Ge => match (&a, &b) {
                (Value::Int(x), Value::Int(y)) => Value::Bool(match op {
                    BinOp::Lt => x < y,
                    BinOp::Le => x <= y,
                    BinOp::Gt => x > y,
                    _ => x >= y,
                }),
                _ => Value::Bool(false),
            },
            BinOp::Add => match (&a, &b) {
                (Value::Int(x), Value::Int(y)) => Value::Int(x.wrapping_add(*y)),
                (Value::Str(_), _) | (_, Value::Str(_)) if !a.is_null() && !b.is_null() => {
                    Value::str(format!("{}{}", a.to_java_string(), b.to_java_string()))
                }
                _ => Value::Null,
            },
            BinOp::Sub | BinOp::Mul | BinOp::Div | BinOp::Mod => match (&a, &b) {
                (Value::Int(x), Value::Int(y)) => match op {
                    BinOp::Sub => Value::Int(x.wrapping_sub(*y)),
                    BinOp::Mul => Value::Int(x.wrapping_mul(*y)),
                    _ if *y == 0 => Value::Null,
                    BinOp::Div => Value::Int(x / y),
                    _ => Value::Int(x % y),
                },
                _ => Value::Null,
            },
            BinOp::Or | BinOp::And => unreachable!(),
        })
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
