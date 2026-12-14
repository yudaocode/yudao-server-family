//! JSON 请求体按 Jackson 2.21.4 默认配置（Spring Boot 3.5 的 `ObjectMapper`，关闭 `FAIL_ON_UNKNOWN_PROPERTIES`）
//! 绑定，错误按 Java `GlobalExceptionHandler#methodArgumentTypeInvalidFormatExceptionHandler` 映射。
//!
//! 请求体先按 Jackson 的词法读成文档树（保留成员顺序、重复的键与数字原文），再由 [`NodeDeserializer`] 按目标类型
//! 逐值转换，一遍绑定、遇错即停，所以先出现的错误先报（Jackson 边读边绑定）：
//! - 只读到根值结束，之后的内容不看（`FAIL_ON_TRAILING_TOKENS` 默认关闭）。语法错误、数字长度超过 1000（整数、
//!   小数、指数三部分的位数之和，不计符号）、嵌套超过 1000 层（`StreamReadConstraints` 默认值）在读到该处时报
//!   系统异常，它之前的值照常绑定，先出现的绑定错误优先；
//! - 重复的键：Jackson 逐次绑定，任一次失败即失败，全部成功取最后一次。这里先按各键最后一次出现的位置绑定一遍，
//!   被覆盖的每次出现再逐个判定：所在位置已知绑定成标量时按同样的转换直接判定，否则只保留通向它的路径再绑定
//!   一遍；取请求体里最先出现的错误；
//! - 标量转换同 Jackson 各类型的反序列化器：整数见 [`jackson::whole_number`]；布尔收 `true`/`True`/`TRUE`
//!   等文本（去首尾空白）和整数（非 0 为 true），小数为类型错误；字符串收数字原文与 `true`/`false`；浮点按
//!   `Double.parseDouble`。去首尾空白后为空或为 `null` 的文本对数值、布尔按 null 处理；
//! - 字符串转集合、对象：空白串转对象、`Map`、字符串集合为 `InvalidFormatException`（值为空），其它为类型错误；
//!   可空的集合、对象字段收到 `""` 按 null 接受（比 Java 宽松，见 `DIFF.md`）；
//! - 根值为 `null` 时同 Spring 报「request body 缺失」。

use std::borrow::Cow;
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::fmt::{self, Write as _};

use serde::de::{
    self, DeserializeOwned, DeserializeSeed, Deserializer, MapAccess, SeqAccess, Visitor,
};

use super::jackson::{self, Failure, MAX_NUMBER_LENGTH, Token};
use crate::error::{Error, Result};

/// 请求体缺失或根值为 `null`（Spring `Required request body is missing`）。
pub(super) const MISSING_BODY: &str = "请求参数类型错误: request body 缺失";
/// 嵌套层数上限（Jackson `StreamReadConstraints` 默认的 1000，根值算第 1 层）。
const MAX_DEPTH: usize = 1000;
/// `serde_json` 识别 `RawValue` 的类型名（`serde_json::raw::TOKEN`）。
const RAW_VALUE_TOKEN: &str = "$serde_json::private::RawValue";
const ROOT: Id = 0;

/// 绑定 JSON 请求体，请求体不能是空白。
pub(super) fn bind<T: DeserializeOwned>(body: &[u8]) -> Result<T> {
    let doc = Doc::parse(body);
    if matches!(doc.nodes[ROOT].kind, Kind::Null) {
        return Err(Error::bad_request(MISSING_BODY.to_owned()));
    }
    let shared = Shared::default();
    let (mut value, mut first) = match doc.run::<T>(&shared, HashMap::new()) {
        Ok(value) => (Some(value), None),
        Err(error) => (None, Some(error)),
    };
    // 被覆盖的重复键：按出现位置逐个绑定，只取它自己范围里、比已知错误更早的错误。同一位置已知绑定成标量时
    // 按同样的转换直接判定，否则只保留通向它的路径再绑定一遍
    let checker = Pass {
        doc: &doc,
        forced: HashMap::new(),
        cursor: Cell::new(0),
        shared: &shared,
    };
    for id in doc.shadowed() {
        let node = &doc.nodes[id];
        if first
            .as_ref()
            .is_some_and(|error| error.time() <= node.start)
        {
            break;
        }
        let result = match doc.scalar_of(&shared, id) {
            Some((scalar, in_option)) => NodeDeserializer {
                pass: &checker,
                id,
                in_option,
            }
            .check(scalar),
            None => doc.run::<T>(&shared, doc.chain(id)).map(drop),
        };
        if let Err(error) = result
            && (node.start..=node.end).contains(&error.time())
        {
            first = Some(error);
            value = None;
        }
    }
    match (value, first) {
        (_, Some(error)) => Err(doc.to_error(error)),
        (Some(value), None) => Ok(value),
        (None, None) => Err(Error::bad_request("请求参数类型错误".to_owned())),
    }
}

type Id = usize;

enum Kind<'a> {
    Null,
    Bool(bool),
    String(Cow<'a, str>),
    /// 数字原文；`float` 表示带小数点或指数。
    Number {
        text: &'a str,
        float: bool,
    },
    Array(Vec<Id>),
    Object(Vec<Member<'a>>),
    /// 读到这里时出现流错误。
    Broken,
}

struct Member<'a> {
    key: Cow<'a, str>,
    value: Id,
    /// 同一对象里后面还有同名的键。
    shadowed: bool,
    /// 同一对象里这个键出现不止一次。
    repeated: bool,
}

struct Node<'a> {
    kind: Kind<'a>,
    /// 值在请求体里的起止字节（不含 `end`）；出现流错误的容器止于出错处。
    start: usize,
    end: usize,
    /// 所在的容器与在其中的下标。
    parent: Option<(Id, usize)>,
    /// 流错误发生在这个值里。
    broken: bool,
}

struct Doc<'a> {
    body: &'a [u8],
    /// 按在请求体里出现的先后排列，根值在最前。
    nodes: Vec<Node<'a>>,
    /// 流错误的位置与原因。
    failure: Option<(usize, String)>,
}

impl<'a> Doc<'a> {
    fn parse(body: &'a [u8]) -> Self {
        let mut parser = Parser {
            body,
            pos: 0,
            nodes: Vec::new(),
            failure: None,
        };
        let root = parser.value(None, 0);
        // 根值是数字时后面要有空白或结束（Jackson `_verifyRootSpace`）
        if parser.failure.is_none()
            && matches!(parser.nodes[root].kind, Kind::Number { .. })
            && parser.peek().is_some_and(|byte| !is_whitespace(byte))
        {
            parser.fail("根值后缺少空白");
            let node = &mut parser.nodes[root];
            node.kind = Kind::Broken;
            node.broken = true;
        }
        Self {
            body,
            nodes: parser.nodes,
            failure: parser.failure,
        }
    }

    /// 绑定一遍；可空字段需要按 null 处理时记下后重来。`forced` 为只绑定其中一个成员的容器。
    fn run<T: DeserializeOwned>(
        &self,
        shared: &Shared,
        forced: HashMap<Id, usize>,
    ) -> std::result::Result<T, BindError> {
        let pass = Pass {
            doc: self,
            forced,
            cursor: Cell::new(0),
            shared,
        };
        loop {
            let root = NodeDeserializer {
                pass: &pass,
                id: ROOT,
                in_option: false,
            };
            match T::deserialize(root) {
                Err(BindError {
                    kind: ErrorKind::Retry(path, target),
                    at,
                    ..
                }) => {
                    if shared.learned.borrow_mut().insert(path, target).is_some() {
                        // 同一位置不会再要求重来，出现即为缺陷，按类型错误返回
                        return Err(BindError {
                            message: "可空字段的空串处理未生效".to_owned(),
                            kind: ErrorKind::Binding,
                            at,
                        });
                    }
                }
                result => return result,
            }
        }
    }

    /// 被覆盖的重复键的值，按出现先后。
    fn shadowed(&self) -> impl Iterator<Item = Id> + '_ {
        (0..self.nodes.len()).filter(|&id| {
            self.nodes[id].parent.is_some_and(|(parent, index)| {
                matches!(&self.nodes[parent].kind, Kind::Object(members) if members[index].shadowed)
            })
        })
    }

    /// 这次出现所在位置已知绑定成的标量。
    fn scalar_of(&self, shared: &Shared, id: Id) -> Option<(Scalar, bool)> {
        let scalars = shared.scalars.borrow();
        if scalars.is_empty() {
            return None;
        }
        scalars.get(&self.path(id, true)).copied()
    }

    /// 从根到 `id` 的路径：每个容器只绑定通向它的那个成员。
    fn chain(&self, id: Id) -> HashMap<Id, usize> {
        let mut forced = HashMap::new();
        let mut current = id;
        while let Some((parent, index)) = self.nodes[current].parent {
            forced.insert(parent, index);
            current = parent;
        }
        forced
    }

    /// Jackson 的字段路径（`a.b[0].c`）；`schema` 时下标写成 `[]`，同一类型位置共用一个键。
    fn path(&self, id: Id, schema: bool) -> String {
        let mut segments = Vec::new();
        let mut current = id;
        while let Some((parent, index)) = self.nodes[current].parent {
            segments.push((parent, index));
            current = parent;
        }
        let mut path = String::new();
        for &(parent, index) in segments.iter().rev() {
            match &self.nodes[parent].kind {
                Kind::Object(members) => {
                    if !path.is_empty() {
                        path.push('.');
                    }
                    path.push_str(&members[index].key);
                }
                _ if schema => path.push_str("[]"),
                _ => {
                    let _ = write!(path, "[{index}]");
                }
            }
        }
        path
    }

    fn to_error(&self, error: BindError) -> Error {
        if matches!(error.kind, ErrorKind::Stream) {
            return Error::internal(error.message);
        }
        let path = error
            .at
            .map(|(_, id)| self.path(id, false))
            .unwrap_or_default();
        match jackson::classify(&error.message) {
            Some(Failure::InvalidFormat(value)) => {
                Error::bad_request(format!("请求参数类型错误:{value}"))
            }
            Some(Failure::MismatchedInput(suffix)) => type_error(&format!("{path}{suffix}")),
            Some(Failure::InputCoercion) => {
                Error::internal(format!("JSON 数值超出 Java 类型范围：{path}"))
            }
            Some(Failure::NumberLength) => {
                Error::internal(format!("JSON 数字长度超过 {MAX_NUMBER_LENGTH}：{path}"))
            }
            // 其它反序列化错误（必填字段缺失、Rust 类型更窄等）按字段路径报类型错误
            None => type_error(&path),
        }
    }
}

fn type_error(path: &str) -> Error {
    if path.is_empty() {
        Error::bad_request("请求参数类型错误".to_owned())
    } else {
        Error::bad_request(format!("请求参数类型错误:{path}"))
    }
}

fn is_whitespace(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | b'\r')
}

/// 按 Jackson 默认特性读 JSON：不收注释、单引号、未加引号的字段名、前导零、`NaN` 与结尾逗号；遇到第一处流错误即停。
struct Parser<'a> {
    body: &'a [u8],
    pos: usize,
    nodes: Vec<Node<'a>>,
    failure: Option<(usize, String)>,
}

impl<'a> Parser<'a> {
    fn peek(&self) -> Option<u8> {
        self.body.get(self.pos).copied()
    }

    fn skip_whitespace(&mut self) {
        while self.peek().is_some_and(is_whitespace) {
            self.pos += 1;
        }
    }

    fn fail(&mut self, reason: &str) {
        let at = self.pos;
        self.failure = Some((at, format!("JSON 请求体第 {at} 字节：{reason}")));
    }

    fn push(&mut self, kind: Kind<'a>, start: usize, parent: Option<(Id, usize)>) -> Id {
        self.nodes.push(Node {
            kind,
            start,
            end: self.pos,
            parent,
            broken: false,
        });
        self.nodes.len() - 1
    }

    /// 在 `start` 处出现流错误。
    fn broken(&mut self, start: usize, parent: Option<(Id, usize)>, reason: &str) -> Id {
        self.pos = start;
        self.fail(reason);
        let id = self.push(Kind::Broken, start, parent);
        self.nodes[id].broken = true;
        id
    }

    fn value(&mut self, parent: Option<(Id, usize)>, depth: usize) -> Id {
        self.skip_whitespace();
        let start = self.pos;
        match self.peek() {
            Some(b'{' | b'[') if depth >= MAX_DEPTH => {
                self.broken(start, parent, "嵌套超过 1000 层")
            }
            Some(b'{') => self.object(parent, depth),
            Some(b'[') => self.array(parent, depth),
            Some(b'"') => match self.string() {
                Some(text) => self.push(Kind::String(text), start, parent),
                None => self.broken(start, parent, "字符串不合法"),
            },
            Some(b'-' | b'0'..=b'9') => self.number(parent),
            Some(b't') => self.literal("true", Kind::Bool(true), parent),
            Some(b'f') => self.literal("false", Kind::Bool(false), parent),
            Some(b'n') => self.literal("null", Kind::Null, parent),
            Some(_) => self.broken(start, parent, "不是合法的 JSON 值"),
            None => self.broken(start, parent, "意外结束"),
        }
    }

    /// 读一个字符串，返回解码后的内容（没有转义时直接借用请求体）；不合法（控制字符、转义错误、非 UTF-8）时
    /// 不移动位置。
    fn string(&mut self) -> Option<Cow<'a, str>> {
        let body = self.body;
        let start = self.pos;
        let mut end = start + 1;
        let mut escaped = false;
        loop {
            match *body.get(end)? {
                b'\\' => {
                    escaped = true;
                    end += 2;
                }
                b'"' => break,
                byte if byte < 0x20 => return None,
                _ => end += 1,
            }
        }
        let text = if escaped {
            Cow::Owned(serde_json::from_slice(&body[start..=end]).ok()?)
        } else {
            Cow::Borrowed(std::str::from_utf8(&body[start + 1..end]).ok()?)
        };
        self.pos = end + 1;
        Some(text)
    }

    fn number(&mut self, parent: Option<(Id, usize)>) -> Id {
        let start = self.pos;
        let body = self.body;
        let mut end = start;
        let digits = |end: &mut usize| {
            let begin = *end;
            while body.get(*end).is_some_and(u8::is_ascii_digit) {
                *end += 1;
            }
            *end - begin
        };
        if body.get(end) == Some(&b'-') {
            end += 1;
        }
        let int_len = digits(&mut end);
        if int_len == 0 || (int_len > 1 && body[end - int_len] == b'0') {
            return self.broken(start, parent, "数字不合法");
        }
        let (mut frac_len, mut exp_len, mut float) = (0, 0, false);
        if body.get(end) == Some(&b'.') {
            end += 1;
            float = true;
            frac_len = digits(&mut end);
            if frac_len == 0 {
                return self.broken(start, parent, "数字不合法");
            }
        }
        if matches!(body.get(end), Some(b'e' | b'E')) {
            end += 1;
            float = true;
            if matches!(body.get(end), Some(b'+' | b'-')) {
                end += 1;
            }
            exp_len = digits(&mut end);
            if exp_len == 0 {
                return self.broken(start, parent, "数字不合法");
            }
        }
        if int_len + frac_len + exp_len > MAX_NUMBER_LENGTH {
            return self.broken(start, parent, "数字长度超过 1000");
        }
        let text = std::str::from_utf8(&body[start..end]).unwrap_or_default();
        self.pos = end;
        self.push(Kind::Number { text, float }, start, parent)
    }

    fn literal(&mut self, word: &str, kind: Kind<'a>, parent: Option<(Id, usize)>) -> Id {
        let start = self.pos;
        let end = start + word.len();
        let follows_word = self
            .body
            .get(end)
            .is_some_and(|&byte| byte.is_ascii_alphanumeric() || byte == b'_');
        if self.body.get(start..end) != Some(word.as_bytes()) || follows_word {
            return self.broken(start, parent, "不是合法的 JSON 值");
        }
        self.pos = end;
        self.push(kind, start, parent)
    }

    fn object(&mut self, parent: Option<(Id, usize)>, depth: usize) -> Id {
        let id = self.push(Kind::Object(Vec::new()), self.pos, parent);
        self.pos += 1;
        let mut members: Vec<Member<'a>> = Vec::new();
        self.skip_whitespace();
        if self.peek() == Some(b'}') {
            self.pos += 1;
        } else {
            loop {
                self.skip_whitespace();
                let key = match self.peek() {
                    Some(b'"') => self.string(),
                    _ => None,
                };
                let Some(key) = key else {
                    self.fail("缺少字段名");
                    break;
                };
                self.skip_whitespace();
                if self.peek() != Some(b':') {
                    self.fail("缺少冒号");
                    break;
                }
                self.pos += 1;
                let value = self.value(Some((id, members.len())), depth + 1);
                members.push(Member {
                    key,
                    value,
                    shadowed: false,
                    repeated: false,
                });
                if self.failure.is_some() {
                    break;
                }
                self.skip_whitespace();
                match self.peek() {
                    Some(b',') => self.pos += 1,
                    Some(b'}') => {
                        self.pos += 1;
                        break;
                    }
                    _ => {
                        self.fail("缺少逗号或右花括号");
                        break;
                    }
                }
            }
        }
        // 同一对象里重复的键：最后一次之前的都被覆盖
        let mut seen: HashMap<&str, (usize, usize)> = HashMap::new();
        for (index, member) in members.iter().enumerate() {
            let entry = seen.entry(&member.key).or_insert((0, index));
            *entry = (entry.0 + 1, index);
        }
        let flags: Vec<(bool, bool)> = members
            .iter()
            .enumerate()
            .map(|(index, member)| {
                let (count, last) = seen[&*member.key];
                (last != index, count > 1)
            })
            .collect();
        for (member, (shadowed, repeated)) in members.iter_mut().zip(flags) {
            member.shadowed = shadowed;
            member.repeated = repeated;
        }
        self.close(id, Kind::Object(members))
    }

    fn array(&mut self, parent: Option<(Id, usize)>, depth: usize) -> Id {
        let id = self.push(Kind::Array(Vec::new()), self.pos, parent);
        self.pos += 1;
        let mut items = Vec::new();
        self.skip_whitespace();
        if self.peek() == Some(b']') {
            self.pos += 1;
        } else {
            loop {
                items.push(self.value(Some((id, items.len())), depth + 1));
                if self.failure.is_some() {
                    break;
                }
                self.skip_whitespace();
                match self.peek() {
                    Some(b',') => self.pos += 1,
                    Some(b']') => {
                        self.pos += 1;
                        break;
                    }
                    _ => {
                        self.fail("缺少逗号或右方括号");
                        break;
                    }
                }
            }
        }
        self.close(id, Kind::Array(items))
    }

    fn close(&mut self, id: Id, kind: Kind<'a>) -> Id {
        let broken = self.failure.is_some();
        let node = &mut self.nodes[id];
        node.kind = kind;
        node.end = self.pos;
        node.broken = broken;
        id
    }
}

/// 可空字段收到按 null 处理的文本时，目标类型的类别。
#[derive(Clone, Copy, Debug)]
enum Target {
    /// 数值、布尔：去首尾空白后为空或为 `null`（同 Jackson）。
    Scalar,
    /// 集合、对象：只有 `""`（比 Java 宽松）。
    Container,
}

/// 重复的键绑定成的标量（对应的 `deserialize_*`）。
#[derive(Clone, Copy, Debug)]
enum Scalar {
    Int,
    Long,
    Float,
    Bool,
    Str,
    /// 未知字段，跳过。
    Ignored,
}

/// 各遍绑定共用的、按类型位置（[`Doc::path`] 的 `schema` 形式）记下的信息。
#[derive(Default)]
struct Shared {
    /// 可空字段按 null 处理的位置。
    learned: RefCell<HashMap<String, Target>>,
    /// 重复的键绑定成标量的位置，以及是否在 `Option` 里。
    scalars: RefCell<HashMap<String, (Scalar, bool)>>,
}

/// 一遍绑定的状态。
struct Pass<'p, 'a> {
    doc: &'p Doc<'a>,
    forced: HashMap<Id, usize>,
    /// 已读到的位置（Jackson 流的当前位置），给错误定先后。
    cursor: Cell<usize>,
    shared: &'p Shared,
}

impl Pass<'_, '_> {
    fn stream_error(&self, id: Id) -> BindError {
        let (at, message) = self
            .doc
            .failure
            .clone()
            .unwrap_or_else(|| (self.doc.nodes[id].start, "JSON 请求体不合法".to_owned()));
        BindError {
            message,
            kind: ErrorKind::Stream,
            at: Some((at, id)),
        }
    }
}

#[derive(Debug)]
pub(super) struct BindError {
    message: String,
    kind: ErrorKind,
    /// 出错时读到的位置与所在的值（最内层）。
    at: Option<(usize, Id)>,
}

#[derive(Debug)]
enum ErrorKind {
    Binding,
    Stream,
    /// 可空字段收到按 null 处理的文本：记下位置后重来。
    Retry(String, Target),
}

impl BindError {
    fn time(&self) -> usize {
        self.at.map_or(0, |(time, _)| time)
    }
}

impl fmt::Display for BindError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for BindError {}

impl de::Error for BindError {
    fn custom<T: fmt::Display>(message: T) -> Self {
        Self {
            message: message.to_string(),
            kind: ErrorKind::Binding,
            at: None,
        }
    }
}

/// `serde_json` 的错误去掉追加的位置。
fn json_error(error: &serde_json::Error) -> BindError {
    let mut message = error.to_string();
    if error.line() > 0 {
        let position = format!(" at line {} column {}", error.line(), error.column());
        if message.ends_with(&position) {
            message.truncate(message.len() - position.len());
        }
    }
    de::Error::custom(message)
}

#[derive(Clone, Copy)]
struct NodeDeserializer<'p, 'a> {
    pass: &'p Pass<'p, 'a>,
    id: Id,
    /// 在 `Option` 里：按 null 处理的文本要求重来，而不是报错。
    in_option: bool,
}

impl<'p, 'a> NodeDeserializer<'p, 'a> {
    fn node(&self) -> &'p Node<'a> {
        &self.pass.doc.nodes[self.id]
    }

    fn child(&self, id: Id) -> Self {
        Self {
            pass: self.pass,
            id,
            in_option: false,
        }
    }

    /// 进入这个值：流错误直接报；记下读到的位置；失败时给错误标上位置与所在的值（最内层优先）。
    fn enter<T>(
        self,
        f: impl FnOnce(Self) -> std::result::Result<T, BindError>,
    ) -> std::result::Result<T, BindError> {
        let node = self.node();
        if matches!(node.kind, Kind::Broken) {
            return Err(self.pass.stream_error(self.id));
        }
        self.pass.cursor.set(node.start);
        f(self).map_err(|error| self.locate(error))
    }

    /// 还没有位置的错误记在这个值上（读到的位置为当前位置）。成员反序列化之后才报的错误（如 `deserialize_with`
    /// 拿到原文后的转换）经此记到成员上。
    fn locate(&self, mut error: BindError) -> BindError {
        if error.at.is_none() {
            error.at = Some((self.pass.cursor.get(), self.id));
        }
        error
    }

    fn token(&self) -> Token<'p> {
        match &self.node().kind {
            Kind::Bool(_) => Token::Bool,
            Kind::String(text) => Token::String(Cow::Borrowed(text)),
            Kind::Number { text, float: false } => Token::Integer(text),
            Kind::Number { text, float: true } => Token::Float(text),
            Kind::Array(_) => Token::Array,
            Kind::Object(_) => Token::Object,
            // 流错误已在 `enter` 报出
            Kind::Null | Kind::Broken => Token::Null,
        }
    }

    /// 收到 null 或按 null 处理的文本：可空字段记下位置后重来，否则 Rust 类型放不下 null，报类型错误。
    fn null_text(&self, target: Target) -> BindError {
        if self.in_option && matches!(self.node().kind, Kind::String(_)) {
            BindError {
                message: String::new(),
                kind: ErrorKind::Retry(self.pass.doc.path(self.id, true), target),
                at: None,
            }
        } else {
            jackson::mismatched_input("")
        }
    }

    /// 这个可空字段的位置已记下按 null 处理。
    fn learned_null(&self, text: &str) -> bool {
        let learned = self.pass.shared.learned.borrow();
        if learned.is_empty() {
            return false;
        }
        match learned.get(&self.pass.doc.path(self.id, true)) {
            Some(Target::Scalar) => jackson::is_null_text(text),
            Some(Target::Container) => text.is_empty(),
            None => false,
        }
    }

    fn whole<T: TryFrom<i64> + jackson::Bounded>(&self) -> std::result::Result<T, BindError> {
        jackson::whole_number::<T, BindError>(self.token())?
            .ok_or_else(|| self.null_text(Target::Scalar))
    }

    /// `Boolean`：`true`/`True`/`TRUE`、`false`/`False`/`FALSE`（去首尾空白）与整数（非 0 为 true），小数为类型错误。
    fn boolean(&self) -> std::result::Result<bool, BindError> {
        match &self.node().kind {
            Kind::Bool(flag) => Ok(*flag),
            Kind::Number { text, float: false } => {
                Ok(text.bytes().any(|byte| matches!(byte, b'1'..=b'9')))
            }
            Kind::String(text) if jackson::is_null_text(text) => {
                Err(self.null_text(Target::Scalar))
            }
            Kind::String(text) => match jackson::java_trim(text) {
                "true" | "True" | "TRUE" => Ok(true),
                "false" | "False" | "FALSE" => Ok(false),
                other => Err(jackson::invalid_format(other)),
            },
            Kind::Null => Err(self.null_text(Target::Scalar)),
            _ => Err(jackson::mismatched_input("")),
        }
    }

    /// `String`：数字取原文、布尔为 `true`/`false`（Jackson `getText`）。
    fn text(&self) -> std::result::Result<&'p str, BindError> {
        match &self.node().kind {
            Kind::String(text) => Ok(text),
            Kind::Number { text, .. } => Ok(text),
            Kind::Bool(flag) => Ok(if *flag { "true" } else { "false" }),
            _ => Err(jackson::mismatched_input("")),
        }
    }

    /// 重复的键绑定成标量时记下（第一次为准），被覆盖的那几次出现据此直接判定。
    fn record(&self, scalar: Scalar) {
        let repeated = self.node().parent.is_some_and(|(parent, index)| {
            matches!(&self.pass.doc.nodes[parent].kind, Kind::Object(members) if members[index].repeated)
        });
        if repeated {
            let path = self.pass.doc.path(self.id, true);
            self.pass
                .shared
                .scalars
                .borrow_mut()
                .entry(path)
                .or_insert((scalar, self.in_option));
        }
    }

    /// 按记下的标量转换判定这次出现能否绑定，同对应的 `deserialize_*`（可空时 null 与按 null 处理的文本可以）。
    fn check(&self, scalar: Scalar) -> std::result::Result<(), BindError> {
        let node = self.node();
        if self.in_option && matches!(node.kind, Kind::Null) {
            return Ok(());
        }
        self.pass.cursor.set(node.start);
        let result = match scalar {
            Scalar::Int => self.whole::<i32>().map(drop),
            Scalar::Long => self.whole::<i64>().map(drop),
            Scalar::Float => self.float().map(drop),
            Scalar::Bool => self.boolean().map(drop),
            Scalar::Str => self.text().map(drop),
            Scalar::Ignored if node.broken => Err(self.pass.stream_error(self.id)),
            Scalar::Ignored => Ok(()),
        };
        match result {
            Err(BindError {
                kind: ErrorKind::Retry(..),
                ..
            }) => Ok(()),
            result => result.map_err(|error| self.locate(error)),
        }
    }

    /// `Double`：数字按 `Double.parseDouble`（超出范围为无穷大）；字符串去首尾空白后另认 `NaN`、`Infinity`、`INF`。
    fn float(&self) -> std::result::Result<f64, BindError> {
        match &self.node().kind {
            Kind::Number { text, .. } => text.parse().map_err(de::Error::custom),
            Kind::String(text) if jackson::is_null_text(text) => {
                Err(self.null_text(Target::Scalar))
            }
            Kind::String(text) => {
                let text = jackson::java_trim(text);
                jackson::check_number_length(text)?;
                java_parse_double(text).ok_or_else(|| jackson::invalid_format(text))
            }
            Kind::Null => Err(self.null_text(Target::Scalar)),
            _ => Err(jackson::mismatched_input("")),
        }
    }

    /// 用 `serde_json` 按这个值的请求体原文反序列化（`RawValue`、枚举）。
    fn json_text(&self) -> std::result::Result<&'a [u8], BindError> {
        let node = self.node();
        if node.broken {
            return Err(self.pass.stream_error(self.id));
        }
        Ok(&self.pass.doc.body[node.start..node.end])
    }

    /// 容器读完：其后出现的流错误此时报出，否则读到容器结尾。
    fn finish(&self) -> std::result::Result<(), BindError> {
        let node = self.node();
        if node.broken {
            return Err(self.pass.stream_error(self.id));
        }
        self.pass.cursor.set(node.end);
        Ok(())
    }

    /// 这个容器要绑定的成员下标：被强制时只有一个，否则对象跳过被覆盖的键。
    fn view(&self, len: usize) -> Vec<usize> {
        if let Some(&index) = self.pass.forced.get(&self.id) {
            return vec![index];
        }
        match &self.node().kind {
            Kind::Object(members) => (0..len).filter(|&i| !members[i].shadowed).collect(),
            _ => (0..len).collect(),
        }
    }
}

/// Java `Double.parseDouble`（Jackson 先认 `INF`、`-INF`）：可带符号与 `d`/`f` 后缀，不收十六进制以外的单词。
fn java_parse_double(text: &str) -> Option<f64> {
    match text {
        "INF" => return Some(f64::INFINITY),
        "-INF" => return Some(f64::NEG_INFINITY),
        _ => {}
    }
    let (negative, rest) = match text.as_bytes().first() {
        Some(b'-') => (true, &text[1..]),
        Some(b'+') => (false, &text[1..]),
        _ => (false, text),
    };
    let value = match rest {
        "Infinity" => f64::INFINITY,
        "NaN" => f64::NAN,
        _ => {
            let digits = rest.strip_suffix(['d', 'D', 'f', 'F']).unwrap_or(rest);
            let valid = digits.bytes().any(|byte| byte.is_ascii_digit())
                && !digits.starts_with(['+', '-'])
                && digits.bytes().all(|byte| {
                    byte.is_ascii_digit() || matches!(byte, b'.' | b'e' | b'E' | b'+' | b'-')
                });
            if !valid {
                return None;
            }
            digits.parse::<f64>().ok()?
        }
    };
    Some(if negative { -value } else { value })
}

macro_rules! whole_number {
    ($($method:ident => $visit:ident($bound:ty, $scalar:ident)),* $(,)?) => {
        $(
            fn $method<V: Visitor<'a>>(self, visitor: V) -> std::result::Result<V::Value, BindError> {
                self.enter(|de| {
                    de.record(Scalar::$scalar);
                    visitor.$visit(de.whole::<$bound>()?)
                })
            }
        )*
    };
}

impl<'a> Deserializer<'a> for NodeDeserializer<'_, 'a> {
    type Error = BindError;

    whole_number! {
        deserialize_i8 => visit_i32(i32, Int),
        deserialize_i16 => visit_i32(i32, Int),
        deserialize_i32 => visit_i32(i32, Int),
        deserialize_u8 => visit_i32(i32, Int),
        deserialize_u16 => visit_i32(i32, Int),
        deserialize_i64 => visit_i64(i64, Long),
        deserialize_u32 => visit_i64(i64, Long),
        deserialize_u64 => visit_i64(i64, Long),
        deserialize_i128 => visit_i64(i64, Long),
        deserialize_u128 => visit_i64(i64, Long),
    }

    fn deserialize_any<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| match &de.node().kind {
            Kind::Bool(flag) => visitor.visit_bool(*flag),
            Kind::String(text) => visitor.visit_str(text),
            Kind::Number { text, float } => {
                if !float {
                    if let Ok(value) = text.parse::<i64>() {
                        return visitor.visit_i64(value);
                    }
                    if let Ok(value) = text.parse::<u64>() {
                        return visitor.visit_u64(value);
                    }
                }
                // 与 `serde_json::Value` 相同：超出 f64 范围的数字放不下
                match text.parse::<f64>() {
                    Ok(value) if value.is_finite() => visitor.visit_f64(value),
                    _ => Err(de::Error::custom(format_args!(
                        "JSON 数字超出 f64 范围：{text}"
                    ))),
                }
            }
            Kind::Array(items) => visitor.visit_seq(Seq::new(de, items)),
            Kind::Object(members) => visitor.visit_map(Map::new(de, members)),
            Kind::Null | Kind::Broken => visitor.visit_unit(),
        })
    }

    fn deserialize_bool<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| {
            de.record(Scalar::Bool);
            visitor.visit_bool(de.boolean()?)
        })
    }

    fn deserialize_f32<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_f64(visitor)
    }

    fn deserialize_f64<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| {
            de.record(Scalar::Float);
            visitor.visit_f64(de.float()?)
        })
    }

    fn deserialize_char<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_str(visitor)
    }

    fn deserialize_str<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| {
            de.record(Scalar::Str);
            visitor.visit_str(de.text()?)
        })
    }

    fn deserialize_string<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_str(visitor)
    }

    fn deserialize_bytes<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_any(visitor)
    }

    fn deserialize_byte_buf<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_any(visitor)
    }

    fn deserialize_option<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| match &de.node().kind {
            Kind::Null => visitor.visit_none(),
            Kind::String(text) if de.learned_null(text) => visitor.visit_none(),
            _ => visitor.visit_some(NodeDeserializer {
                in_option: true,
                ..de
            }),
        })
    }

    fn deserialize_unit<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| match de.node().kind {
            Kind::Null => visitor.visit_unit(),
            _ => Err(jackson::mismatched_input("")),
        })
    }

    fn deserialize_unit_struct<V: Visitor<'a>>(
        self,
        _name: &'static str,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_unit(visitor)
    }

    fn deserialize_newtype_struct<V: Visitor<'a>>(
        self,
        name: &'static str,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        if name == RAW_VALUE_TOKEN {
            // `web::jackson` 的逐值字段：交给 serde_json 按原文读
            return self.enter(|de| {
                let mut json = serde_json::Deserializer::from_slice(de.json_text()?);
                (&mut json)
                    .deserialize_newtype_struct(name, visitor)
                    .map_err(|error| json_error(&error))
            });
        }
        self.enter(|de| visitor.visit_newtype_struct(de))
    }

    fn deserialize_seq<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| match &de.node().kind {
            Kind::Array(items) => visitor.visit_seq(Seq::new(de, items)),
            Kind::String(text) if text.is_empty() && de.in_option => {
                Err(de.null_text(Target::Container))
            }
            // 空白串：字符串集合（`StringCollectionDeserializer`）为 `InvalidFormatException`，其它集合为类型错误
            Kind::String(text) if jackson::java_trim(text).is_empty() => {
                match visitor.visit_seq(ElementProbe { done: false }) {
                    Err(error) if error.message == ELEMENT_IS_STRING => {
                        Err(jackson::invalid_format(""))
                    }
                    _ => Err(jackson::mismatched_input("")),
                }
            }
            _ => Err(jackson::mismatched_input("")),
        })
    }

    fn deserialize_tuple<V: Visitor<'a>>(
        self,
        _len: usize,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_seq(visitor)
    }

    fn deserialize_tuple_struct<V: Visitor<'a>>(
        self,
        _name: &'static str,
        _len: usize,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_seq(visitor)
    }

    fn deserialize_map<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| match &de.node().kind {
            Kind::Object(members) => visitor.visit_map(Map::new(de, members)),
            Kind::String(text) if text.is_empty() && de.in_option => {
                Err(de.null_text(Target::Container))
            }
            // Jackson：空白串转对象、`Map` 为 `InvalidFormatException`（值为空），其它字符串为类型错误
            Kind::String(text) if jackson::java_trim(text).is_empty() => {
                Err(jackson::invalid_format(""))
            }
            _ => Err(jackson::mismatched_input("")),
        })
    }

    fn deserialize_struct<V: Visitor<'a>>(
        self,
        _name: &'static str,
        _fields: &'static [&'static str],
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_map(visitor)
    }

    fn deserialize_enum<V: Visitor<'a>>(
        self,
        name: &'static str,
        variants: &'static [&'static str],
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| {
            let mut json = serde_json::Deserializer::from_slice(de.json_text()?);
            (&mut json)
                .deserialize_enum(name, variants, visitor)
                .map_err(|error| json_error(&error))
        })
    }

    fn deserialize_identifier<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_str(visitor)
    }

    /// 未知字段跳过，但其中的流错误照报（Jackson `skipChildren` 同样要读完）。
    fn deserialize_ignored_any<V: Visitor<'a>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| {
            de.record(Scalar::Ignored);
            if de.node().broken {
                return Err(de.pass.stream_error(de.id));
            }
            visitor.visit_unit()
        })
    }
}

const ELEMENT_IS_STRING: &str = "\u{0}json-bind:element-is-string";

/// 只看集合的成员类型：成员（可空）为字符串时以 [`ELEMENT_IS_STRING`] 失败，其它类型以别的错误失败。
struct ElementProbe {
    done: bool,
}

impl<'a> SeqAccess<'a> for ElementProbe {
    type Error = BindError;

    fn next_element_seed<T: DeserializeSeed<'a>>(
        &mut self,
        seed: T,
    ) -> std::result::Result<Option<T::Value>, BindError> {
        if std::mem::replace(&mut self.done, true) {
            return Ok(None);
        }
        seed.deserialize(ElementKind).map(Some)
    }
}

struct ElementKind;

impl<'de> Deserializer<'de> for ElementKind {
    type Error = BindError;

    fn deserialize_any<V: Visitor<'de>>(
        self,
        _visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        Err(de::Error::custom("集合成员不是字符串"))
    }

    fn deserialize_str<V: Visitor<'de>>(
        self,
        _visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        Err(de::Error::custom(ELEMENT_IS_STRING))
    }

    fn deserialize_string<V: Visitor<'de>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.deserialize_str(visitor)
    }

    fn deserialize_option<V: Visitor<'de>>(
        self,
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        visitor.visit_some(self)
    }

    serde::forward_to_deserialize_any! {
        bool i8 i16 i32 i64 i128 u8 u16 u32 u64 u128 f32 f64 char bytes byte_buf unit unit_struct
        newtype_struct seq tuple tuple_struct map struct enum identifier ignored_any
    }
}

struct Seq<'p, 'a> {
    de: NodeDeserializer<'p, 'a>,
    items: &'p [Id],
    view: std::vec::IntoIter<usize>,
}

impl<'p, 'a> Seq<'p, 'a> {
    fn new(de: NodeDeserializer<'p, 'a>, items: &'p [Id]) -> Self {
        let view = de.view(items.len()).into_iter();
        Self { de, items, view }
    }
}

impl<'a> SeqAccess<'a> for Seq<'_, 'a> {
    type Error = BindError;

    fn next_element_seed<T: DeserializeSeed<'a>>(
        &mut self,
        seed: T,
    ) -> std::result::Result<Option<T::Value>, BindError> {
        match self.view.next() {
            Some(index) => {
                let child = self.de.child(self.items[index]);
                seed.deserialize(child)
                    .map(Some)
                    .map_err(|error| child.locate(error))
            }
            None => self.de.finish().map(|()| None),
        }
    }

    fn size_hint(&self) -> Option<usize> {
        Some(self.view.len())
    }
}

struct Map<'p, 'a> {
    de: NodeDeserializer<'p, 'a>,
    members: &'p [Member<'a>],
    view: std::vec::IntoIter<usize>,
    value: Option<Id>,
}

impl<'p, 'a> Map<'p, 'a> {
    fn new(de: NodeDeserializer<'p, 'a>, members: &'p [Member<'a>]) -> Self {
        let view = de.view(members.len()).into_iter();
        Self {
            de,
            members,
            view,
            value: None,
        }
    }
}

impl<'a> MapAccess<'a> for Map<'_, 'a> {
    type Error = BindError;

    fn next_key_seed<K: DeserializeSeed<'a>>(
        &mut self,
        seed: K,
    ) -> std::result::Result<Option<K::Value>, BindError> {
        let Some(index) = self.view.next() else {
            return self.de.finish().map(|()| None);
        };
        let member = &self.members[index];
        self.value = Some(member.value);
        seed.deserialize(de::value::StrDeserializer::<BindError>::new(&member.key))
            .map(Some)
    }

    fn next_value_seed<V: DeserializeSeed<'a>>(
        &mut self,
        seed: V,
    ) -> std::result::Result<V::Value, BindError> {
        let id = self
            .value
            .take()
            .ok_or_else(|| <BindError as de::Error>::custom("读取值之前没有读取键"))?;
        let child = self.de.child(id);
        seed.deserialize(child).map_err(|error| child.locate(error))
    }

    fn size_hint(&self) -> Option<usize> {
        Some(self.view.len())
    }
}

#[cfg(test)]
mod tests {
    use std::collections::{BTreeMap, HashMap};

    use serde::Deserialize;
    use serde_json::Value;

    use crate::error::Error;
    use crate::web::parse_json_body;

    /// 对照用例与 Java 结果：`fixtures/JacksonBindingProbe.java` 在 JDK 17.0.17 + Jackson 2.21.4 下生成。
    const CASES: &str = include_str!("fixtures/jackson-binding.cases");
    const JAVA: &str = include_str!("fixtures/jackson-binding.java.out");
    const ALL_NULL: &str = "200 deptId=null sort=null enabled=null name=null ids=null tags=null child=null children=null m=null";

    /// 已知与 Java 不同的用例：标签、Rust 的结果、原因（见 `DIFF.md`）。测试同时确认它们确实与 Java 不同。
    const KNOWN: &[(&str, &str, &str)] = &[
        ("type-empty-list", ALL_NULL, "可空集合收到空串按 null 接受"),
        ("children-empty", ALL_NULL, "可空集合收到空串按 null 接受"),
        ("tags-empty", ALL_NULL, "可空集合收到空串按 null 接受"),
        ("child-empty", ALL_NULL, "可空对象收到空串按 null 接受"),
        ("map-empty", ALL_NULL, "可空 Map 收到空串按 null 接受"),
        (
            "map-big",
            "200 deptId=null sort=null enabled=null name=null ids=null tags=null child=null children=null m={a=1.111111111111111e+29}",
            "通用 JSON 值放不下 BigInteger，按 f64 保存",
        ),
        (
            "lone-surrogate",
            "500",
            "单独的代理项转义不能放进 Rust 字符串",
        ),
        // Jackson 得 null，Spring 对必填的 `@RequestBody` 报 `Required request body is missing`
        // （spring-webmvc 6.2 `RequestResponseBodyMethodProcessor`），HTTP 层与 Java 相同
        (
            "root-null",
            "400 请求参数类型错误: request body 缺失",
            "Spring 层处理",
        ),
    ];

    /// 对照 Java 探针的 `Form`。
    #[derive(Debug, Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct Form {
        dept_id: Option<i64>,
        sort: Option<i32>,
        enabled: Option<bool>,
        name: Option<String>,
        ids: Option<Vec<Option<i64>>>,
        tags: Option<Vec<Option<String>>>,
        child: Option<Child>,
        children: Option<Vec<Child>>,
        m: Option<BTreeMap<String, Value>>,
    }

    #[derive(Debug, Deserialize)]
    struct Child {
        sort: Option<i32>,
        name: Option<String>,
    }

    fn java<T: ToString>(value: Option<T>) -> String {
        value.map_or_else(|| "null".to_owned(), |value| value.to_string())
    }

    fn quote(text: Option<&str>) -> String {
        text.map_or_else(|| "null".to_owned(), |text| format!("\"{text}\""))
    }

    fn list<T>(items: Option<&Vec<T>>, item: impl Fn(&T) -> String) -> String {
        items.map_or_else(
            || "null".to_owned(),
            |items| {
                format!(
                    "[{}]",
                    items.iter().map(item).collect::<Vec<_>>().join(", ")
                )
            },
        )
    }

    fn child(child: &Child) -> String {
        format!(
            "{{sort={} name={}}}",
            java(child.sort),
            quote(child.name.as_deref())
        )
    }

    /// Java `Map`/`List`/标量的 `toString`。
    fn value(value: &Value) -> String {
        match value {
            Value::Null => "null".to_owned(),
            Value::String(text) => text.clone(),
            Value::Array(items) => list(Some(items), self::value),
            Value::Object(map) => format!(
                "{{{}}}",
                map.iter()
                    .map(|(key, item)| format!("{key}={}", self::value(item)))
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
            other => other.to_string(),
        }
    }

    /// 与 Java 探针相同的输出格式。
    fn run(body: &str) -> String {
        match parse_json_body::<Form>(body.as_bytes()) {
            Ok(form) => format!(
                "200 deptId={} sort={} enabled={} name={} ids={} tags={} child={} children={} m={}",
                java(form.dept_id),
                java(form.sort),
                java(form.enabled),
                quote(form.name.as_deref()),
                list(form.ids.as_ref(), |id| java(*id)),
                list(form.tags.as_ref(), |tag| quote(tag.as_deref())),
                form.child.as_ref().map_or_else(|| "null".to_owned(), child),
                list(form.children.as_ref(), child),
                form.m.as_ref().map_or_else(
                    || "null".to_owned(),
                    |map| value(&Value::Object(map.clone().into_iter().collect()))
                ),
            ),
            Err(Error::Service { code, msg }) => format!("{code} {msg}"),
            Err(Error::Internal(_)) => "500".to_owned(),
        }
    }

    /// `{D:n}`、`{A:n}`、`{O:n}`、`{C:n}` 展开为 n 个 1、a、[、]。
    fn expand(body: &str) -> String {
        let mut out = String::new();
        let mut rest = body;
        while let Some(start) = rest.find('{') {
            let tail = &rest[start..];
            let unit = tail[1..].chars().next().and_then(|c| "DAOC".find(c));
            match (unit, tail.get(2..3), tail.find('}')) {
                (Some(unit), Some(":"), Some(end)) => {
                    out.push_str(&rest[..start]);
                    let count: usize = tail[3..end].parse().unwrap();
                    out.push_str(&["1", "a", "[", "]"][unit].repeat(count));
                    rest = &tail[end + 1..];
                }
                _ => {
                    out.push_str(&rest[..=start]);
                    rest = &rest[start + 1..];
                }
            }
        }
        out.push_str(rest);
        out
    }

    /// Java 的结果去掉方括号里的异常说明，系统异常只比 500。
    fn java_results() -> HashMap<&'static str, &'static str> {
        JAVA.lines()
            .filter_map(|line| line.split_once('\t'))
            .map(|(label, result)| {
                let result = result.split("  [").next().unwrap_or(result);
                (
                    label,
                    if result.starts_with("500") {
                        "500"
                    } else {
                        result
                    },
                )
            })
            .collect()
    }

    #[test]
    fn matches_jackson_probe() {
        let java = java_results();
        let mut mismatches = Vec::new();
        let mut count = 0;
        for line in CASES
            .lines()
            .filter(|line| !line.is_empty() && !line.starts_with('#'))
        {
            let (label, body) = line.split_once('\t').unwrap();
            let actual = run(&expand(body));
            let java_result = java[label];
            let expected = match KNOWN.iter().find(|(known, ..)| *known == label) {
                Some((_, rust, _)) => {
                    assert_ne!(*rust, java_result, "{label} 已与 Java 相同，移出 KNOWN");
                    *rust
                }
                None => java_result,
            };
            if actual != expected {
                mismatches.push(format!("{label}\n  rust: {actual}\n  java: {java_result}"));
            }
            count += 1;
        }
        assert_eq!(count, java.len());
        assert!(mismatches.is_empty(), "{}", mismatches.join("\n"));
    }

    fn parse(body: &str) -> String {
        run(body)
    }

    /// 复核 316f043 第 1 点：重复键里先出现的那次绑定失败时，即使最后一次能绑定也要报错（Java 逐次绑定）。
    #[test]
    fn duplicate_keys_bind_every_occurrence() {
        for (body, expected) in [
            (
                r#"{"name":12,"deptId":"x","deptId":1}"#,
                "400 请求参数类型错误:x",
            ),
            (r#"{"deptId":1,"deptId":"x"}"#, "400 请求参数类型错误:x"),
            (
                r#"{"sort":1,"sort":"y","deptId":"x"}"#,
                "400 请求参数类型错误:y",
            ),
            (
                r#"{"child":{"sort":"x"},"child":{"sort":1}}"#,
                "400 请求参数类型错误:x",
            ),
            (
                r#"{"children":[{"sort":1},{"sort":"x","sort":2}]}"#,
                "400 请求参数类型错误:x",
            ),
            (r#"{"sort":"x","sort":"#, "400 请求参数类型错误:x"),
            (r#"{"deptId":9223372036854775808,"deptId":1}"#, "500"),
        ] {
            assert_eq!(parse(body), expected, "{body}");
        }
        assert!(
            parse(r#"{"deptId":"1","deptId":2,"other":"x","other":{}}"#)
                .starts_with("200 deptId=2 ")
        );
        assert!(
            parse(r#"{"child":{"sort":"1","name":2},"child":{"sort":3}}"#)
                .contains(" child={sort=3 name=null} ")
        );
    }

    /// 复核第 3 点：多个字段出错时按请求体里的先后报第一个（不再按字段名排序）。
    #[test]
    fn errors_follow_document_order() {
        for (body, expected) in [
            (
                r#"{"name":12,"sort":"x","deptId":"y"}"#,
                "400 请求参数类型错误:x",
            ),
            (r#"{"deptId":"y","sort":"x"}"#, "400 请求参数类型错误:y"),
            (r#"{"sort":true,"deptId":"y"}"#, "400 请求参数类型错误:sort"),
            (
                r#"{"child":{"sort":"x"},"deptId":"y"}"#,
                "400 请求参数类型错误:x",
            ),
            (r#"{"sort":"x","other":01}"#, "400 请求参数类型错误:x"),
            (r#"{"other":01,"sort":"x"}"#, "500"),
        ] {
            assert_eq!(parse(body), expected, "{body}");
        }
    }

    /// 复核第 3、5 点：数字保留原文，长度上限 1000 按整数位 + 小数位 + 指数位计。
    #[test]
    fn number_literals_and_length() {
        let digits = |count: usize| "1".repeat(count);
        assert!(parse(&format!(r#"{{"name":{}}}"#, digits(400))).contains(&digits(400)));
        assert!(parse(&format!(r#"{{"other":{}}}"#, digits(1000))).starts_with("200 "));
        assert_eq!(parse(&format!(r#"{{"other":{}}}"#, digits(1001))), "500");
        assert!(parse(&format!(r#"{{"name":1.{}e+10}}"#, digits(997))).starts_with("200 "));
        assert_eq!(
            parse(&format!(r#"{{"name":1.{}e+10}}"#, digits(998))),
            "500"
        );
        assert_eq!(parse(&format!(r#"{{"deptId":{}}}"#, digits(400))), "500");
        assert!(
            parse(r#"{"name":1.50,"tags":[1e3,-0,true]}"#)
                .contains(r#"name="1.50" ids=null tags=["1e3", "-0", "true"]"#)
        );
    }

    /// 大量重复的键、大量可空字段收到空串：工作量随请求体线性增长（标量位置的重复键直接判定，按 null 处理的
    /// 位置按类型位置只记一次）。
    #[test]
    fn many_duplicates_and_blank_fields() {
        let count = 20_000;
        let body = format!(r#"{{{}"sort":"x"}}"#, r#""sort":1,"#.repeat(count));
        assert_eq!(parse(&body), "400 请求参数类型错误:x");
        let body = format!(
            r#"{{{}"sort":2}}"#,
            r#""sort":"1","other":{"a":[1]},"#.repeat(count)
        );
        assert!(parse(&body).starts_with("200 deptId=null sort=2 "));
        let body = format!(
            r#"{{"children":[{}{{"sort":""}}]}}"#,
            r#"{"sort":"","name":""},"#.repeat(count)
        );
        assert!(parse(&body).starts_with("200 "));
    }

    /// 嵌套 1000 层（根值算第 1 层）以内照常绑定，通用 JSON 值字段也不爆栈。
    #[test]
    fn deep_nesting_within_limit() {
        let depth = 998;
        let body = format!(
            r#"{{"m":{{"a":{}{}}}}}"#,
            "[".repeat(depth),
            "]".repeat(depth)
        );
        assert!(parse(&body).starts_with("200 "));
        let body = format!(
            r#"{{"m":{{"a":{}{}}}}}"#,
            "[".repeat(depth + 1),
            "]".repeat(depth + 1)
        );
        assert_eq!(parse(&body), "500");
    }
}
