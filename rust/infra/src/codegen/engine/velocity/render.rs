//! 语法树求值。

use std::any::Any;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::Arc;

use yudao_framework::common::util::str::trim_space_and_c0_controls;

use super::parser::{BinOp, Expr, Macro, Node, Part, Reference, Template};
use super::{Engine, Object, Value};

/// 控制流：`#break` 跳出最近的 `#foreach`、宏或模板。
enum Flow {
    Normal,
    Break,
}

type RenderResult<T> = Result<T, String>;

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

pub(super) fn render(
    engine: &Engine,
    name: &str,
    globals: HashMap<String, Value>,
) -> RenderResult<String> {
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

fn property(value: &Value, name: &str) -> Value {
    match value {
        Value::Obj(object) => object.property(name).unwrap_or(Value::Null),
        _ => Value::Null,
    }
}

fn index_value(value: &Value, index: &Value) -> RenderResult<Value> {
    match (value, index) {
        (Value::List(items), Value::Int(i)) => usize::try_from(*i)
            .ok()
            .and_then(|i| items.get(i).cloned())
            .ok_or_else(|| format!("下标越界：{i}")),
        _ => Ok(Value::Null),
    }
}

/// Java `String.substring` 的下标是 UTF-16 单元；模板只对标识符取子串，这里按字符计。
fn substring(text: &str, begin: i64, end: Option<i64>) -> RenderResult<Value> {
    let chars: Vec<char> = text.chars().collect();
    let len = chars.len() as i64;
    let end = end.unwrap_or(len);
    if begin < 0 || end > len || begin > end {
        return Err(format!("substring 下标越界：{begin}, {end}, 长度 {len}"));
    }
    Ok(Value::str(
        chars[begin as usize..end as usize]
            .iter()
            .collect::<String>(),
    ))
}

fn int_arg(args: &[Value], index: usize) -> RenderResult<i64> {
    match args.get(index) {
        Some(Value::Int(value)) => Ok(*value),
        _ => Err("方法参数应为整数".into()),
    }
}

fn str_arg(args: &[Value], index: usize) -> RenderResult<String> {
    match args.get(index) {
        Some(Value::Null) | None => Err("方法参数为 null".into()),
        Some(value) => Ok(value.to_java_string()),
    }
}

/// 方法调用；没有该方法时为 null（引用原样输出），方法抛异常时报错。
fn call(value: &Value, name: &str, args: &[Value]) -> RenderResult<Value> {
    if name == "equals" && args.len() == 1 {
        return Ok(Value::Bool(value.java_equals(&args[0])));
    }
    if name == "toString" && args.is_empty() {
        return Ok(Value::str(value.to_java_string()));
    }
    match value {
        Value::Str(text) => {
            let text: &str = text;
            Ok(match (name, args.len()) {
                ("length", 0) => Value::Int(text.chars().count() as i64),
                ("isEmpty", 0) => Value::Bool(text.is_empty()),
                ("toUpperCase", 0) => Value::str(text.to_uppercase()),
                ("toLowerCase", 0) => Value::str(text.to_lowercase()),
                ("trim", 0) => Value::str(trim_space_and_c0_controls(text)),
                ("substring", 1) => substring(text, int_arg(args, 0)?, None)?,
                ("substring", 2) => substring(text, int_arg(args, 0)?, Some(int_arg(args, 1)?))?,
                ("contains", 1) => Value::Bool(text.contains(str_arg(args, 0)?.as_str())),
                ("startsWith", 1) => Value::Bool(text.starts_with(str_arg(args, 0)?.as_str())),
                ("endsWith", 1) => Value::Bool(text.ends_with(str_arg(args, 0)?.as_str())),
                ("equalsIgnoreCase", 1) => Value::Bool(match &args[0] {
                    Value::Str(other) => text.to_lowercase() == other.to_lowercase(),
                    _ => false,
                }),
                ("replace", 2) => {
                    Value::str(text.replace(str_arg(args, 0)?.as_str(), &str_arg(args, 1)?))
                }
                ("indexOf", 1) => {
                    let needle = str_arg(args, 0)?;
                    Value::Int(
                        text.find(needle.as_str())
                            .map_or(-1, |at| text[..at].chars().count() as i64),
                    )
                }
                _ => Value::Null,
            })
        }
        Value::List(items) => Ok(match (name, args.len()) {
            ("size", 0) => Value::Int(items.len() as i64),
            ("isEmpty", 0) => Value::Bool(items.is_empty()),
            ("get", 1) => index_value(value, &args[0])?,
            ("contains", 1) => Value::Bool(items.iter().any(|item| item.java_equals(&args[0]))),
            _ => Value::Null,
        }),
        Value::Obj(object) => Ok(object.call(name, args)?.unwrap_or(Value::Null)),
        Value::Int(_) | Value::Bool(_) | Value::Null => Ok(Value::Null),
    }
}
