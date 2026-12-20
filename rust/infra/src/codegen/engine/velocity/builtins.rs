//! 模板里的值与对象，以及字符串、列表的内置方法（对应 Velocity 对 Java 对象的反射调用）。

use std::any::Any;
use std::fmt::Write as _;
use std::rc::Rc;

use yudao_framework::common::util::str::trim_space_and_c0_controls;

/// 求值结果：错误为报给调用方的说明（对应 Velocity 抛出的异常）。
pub(super) type RenderResult<T> = Result<T, String>;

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

pub(super) fn property(value: &Value, name: &str) -> Value {
    match value {
        Value::Obj(object) => object.property(name).unwrap_or(Value::Null),
        _ => Value::Null,
    }
}

pub(super) fn index_value(value: &Value, index: &Value) -> RenderResult<Value> {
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
pub(super) fn call(value: &Value, name: &str, args: &[Value]) -> RenderResult<Value> {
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
