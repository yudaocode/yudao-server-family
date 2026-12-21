//! JSON 请求体按 Jackson 2.21.4 默认配置（Spring Boot 3.5 的 `ObjectMapper`，关闭 `FAIL_ON_UNKNOWN_PROPERTIES`）
//! 绑定，错误按 Java `GlobalExceptionHandler#methodArgumentTypeInvalidFormatExceptionHandler` 映射。
//!
//! 请求体先按 Jackson 的词法读成保序的文档树（保留成员顺序、重复的键与数字原文），再由 [`NodeDeserializer`] 按
//! 目标类型逐值转换。结果与错误按 Jackson 边读边绑定的语义（先出现的错误先报）；做法与 Jackson 不同，额外开销
//! 见下面「工作量与内存」：
//! - 只读到根值结束，之后的内容不看（`FAIL_ON_TRAILING_TOKENS` 默认关闭）。语法错误、数字长度超过 1000（整数、
//!   小数、指数三部分的位数之和，不计符号）、嵌套超过 1000 层（`StreamReadConstraints` 默认值）在读到该处时报
//!   系统异常，它之前的值照常绑定，先出现的绑定错误优先；
//! - 重复的键：Jackson 逐次绑定，任一次失败即失败，全部成功取最后一次。`Map` 与通用 JSON 值的成员按出现顺序逐个
//!   交给目标类型（值取最后一次）；结构体不收重复字段，先按各键最后一次出现的位置绑定一遍，被覆盖的每次出现再
//!   单独判定：所在位置已记下绑定成标量时按同样的转换直接判定，复合值从根值起只保留通向它的路径重新绑定一遍
//!   （它里面再被覆盖的成员同样单独判定）；取请求体里最先出现的错误；
//! - `web::jackson` 按原文判定的字段（`RawValue`）：值里其后才出现语法错误时，只把已读到的部分交给它（对象为
//!   `{}`，数组为已读完的成员），它按起始记号或成员报的错误先于语法错误，都通过时再报语法错误（Jackson 按起始
//!   记号判定 `Integer`、`Long`，`List<String>` 逐个成员判定）；
//! - 标量转换同 Jackson 各类型的反序列化器：整数见 [`jackson::whole_number`]；布尔收 `true`/`True`/`TRUE`
//!   等文本（去首尾空白）和整数（非 0 为 true），小数为类型错误；字符串收数字原文与 `true`/`false`；浮点按
//!   `Double.parseDouble`。去首尾空白后为空或为 `null` 的文本对数值、布尔按 null 处理；
//! - 字符串转集合、对象：空白串转对象、`Map`、字符串集合为 `InvalidFormatException`（值为空），其它为类型错误；
//!   可空的集合、对象字段收到 `""` 按 null 接受（比 Java 宽松，见 `DIFF.md`）；
//! - 根值为 `null` 时同 Spring 报「request body 缺失」。
//!
//! 工作量与内存（下面是按源码推出的上界，不是性能实测；普通业务请求的实测是各遍访问值的次数与值的个数之比，
//! 见 `tests::work_is_linear_for_business_bodies`）：
//! - 文档树最多 [`MAX_NODES`] 个值，超出时在读到该处报系统异常（处理同嵌套上限，Jackson 默认不限个数）。节点、
//!   成员表、带转义的字符串解码结果都随值的个数和请求体长度线性增长，请求体另有 32 MiB 上限；
//! - 不算下面的整遍重来，每个值只被访问一次：主绑定访问未被覆盖的部分，被覆盖的结构体成员的子树只在它自己那一遍
//!   里访问，那一遍另外从根值走到它，路径长度不超过目标类型的嵌套深度（请求 DTO 都不递归，通用 JSON 值里没有
//!   结构体）；`Map` 与通用 JSON 值的重复成员在主绑定里逐个交出，不另起一遍；
//! - 可空字段收到按 null 处理的文本时记下该类型位置后整遍重来，每个类型位置（数组下标、`Map` 的键不区分）最多
//!   一次，遍数上限由目标类型决定、与请求体无关。

use std::borrow::Cow;
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::fmt::{self, Write as _};

use serde::de::{
    self, DeserializeOwned, DeserializeSeed, Deserializer, MapAccess, SeqAccess, Visitor,
};

use super::jackson::{self, Failure, MAX_NUMBER_LENGTH, Token};
use crate::common::exception::{Error, Result};

/// 请求体缺失或根值为 `null`（Spring `Required request body is missing`）。
pub(in crate::web) const MISSING_BODY: &str = "请求参数类型错误: request body 缺失";
/// 嵌套层数上限（Jackson `StreamReadConstraints` 默认的 1000，根值算第 1 层）。
const MAX_DEPTH: usize = 1000;
/// 文档树的值个数上限（Rust 额外加的，Jackson 的 `maxTokenCount` 默认不限）。普通业务请求最多几千个值（单测语料里
/// 代码生成保存 400 列约 6400 个、给角色分配 8000 个菜单约 8000 个），留出一个数量级以上的余量；按节点与成员的
/// 大小，树本身不超过约 25 MB（`tests::node_sizes` 核对）。
pub(super) const MAX_NODES: usize = 200_000;
/// `serde_json` 识别 `RawValue` 的类型名（`serde_json::raw::TOKEN`）。
const RAW_VALUE_TOKEN: &str = "$serde_json::private::RawValue";
const ROOT: Id = 0;

/// 绑定 JSON 请求体，请求体不能是空白。
pub(in crate::web) fn bind<T: DeserializeOwned>(body: &[u8]) -> Result<T> {
    let doc = Doc::parse(body);
    if matches!(doc.nodes[ROOT].kind, Kind::Null) {
        return Err(Error::bad_request(MISSING_BODY.to_owned()));
    }
    let shared = Shared::new(doc.nodes.len());
    let (value, first) = bind_doc::<T>(&doc, &shared);
    match (value, first) {
        (_, Some(error)) => Err(doc.to_error(error)),
        (Some(value), None) => Ok(value),
        (None, None) => Err(Error::bad_request("请求参数类型错误".to_owned())),
    }
}

/// 主绑定之后逐个判定结构体里被覆盖的重复键，返回绑定结果与请求体里最先出现的错误。
fn bind_doc<T: DeserializeOwned>(doc: &Doc<'_>, shared: &Shared) -> (Option<T>, Option<BindError>) {
    let (mut value, mut first) = match doc.run::<T>(shared, HashMap::new()) {
        Ok(value) => (Some(value), None),
        Err(error) => (None, Some(error)),
    };
    // 结构体里被覆盖的重复键（`Map`、通用 JSON 值的已在绑定时逐个交过）：按出现位置逐个绑定，只取它自己范围里、
    // 比已知错误更早的错误。同一位置已知绑定成标量时按同样的转换直接判定，否则只保留通向它的路径再绑定一遍。
    // 所在的对象在之前某一遍里当作结构体绑定过才需要判定：没有绑定到的（未知字段跳过的子树、在已知错误之后）
    // 不影响结果；按出现先后处理，外层被覆盖成员的那一遍先于它里面的成员
    let checker = Pass {
        doc,
        forced: HashMap::new(),
        cursor: Cell::new(0),
        shared,
    };
    for id in 0..doc.nodes.len() {
        if !doc.shadowed_in_struct(shared, id) {
            continue;
        }
        let node = &doc.nodes[id];
        if first
            .as_ref()
            .is_some_and(|error| error.time() <= node.start)
        {
            break;
        }
        let result = match doc.scalar_of(shared, id) {
            Some((scalar, in_option)) => NodeDeserializer {
                pass: &checker,
                id,
                in_option,
            }
            .check(scalar),
            None => doc.run::<T>(shared, doc.chain(id)).map(drop),
        };
        if let Err(error) = result
            && (node.start..=node.end).contains(&error.time())
        {
            first = Some(error);
            value = None;
        }
    }
    (value, first)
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

    /// 被覆盖的重复键的值，且所在对象已当作结构体绑定过。
    fn shadowed_in_struct(&self, shared: &Shared, id: Id) -> bool {
        self.nodes[id].parent.is_some_and(|(parent, index)| {
            matches!(&self.nodes[parent].kind, Kind::Object(members) if members[index].shadowed)
                && shared.is_struct(parent)
        })
    }

    /// 这次出现所在位置已知绑定成的标量。
    fn scalar_of(&self, shared: &Shared, id: Id) -> Option<(Scalar, bool)> {
        let scalars = shared.scalars.borrow();
        if scalars.is_empty() {
            return None;
        }
        scalars.get(&self.path(id, Some(shared))).copied()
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

    /// Jackson 的字段路径（`a.b[0].c`）。给出 `schema` 时是类型位置的键：下标写成 `[]`，结构体以外的对象（`Map`、
    /// 通用 JSON 值、未绑定的）的键写成 `{}`，同一类型位置共用一个键，个数只取决于目标类型。
    fn path(&self, id: Id, schema: Option<&Shared>) -> String {
        let mut segments = Vec::new();
        let mut current = id;
        while let Some((parent, index)) = self.nodes[current].parent {
            segments.push((parent, index));
            current = parent;
        }
        let mut path = String::new();
        for &(parent, index) in segments.iter().rev() {
            match &self.nodes[parent].kind {
                Kind::Object(_) if schema.is_some_and(|shared| !shared.is_struct(parent)) => {
                    path.push_str(".{}");
                }
                Kind::Object(members) => {
                    if !path.is_empty() {
                        path.push('.');
                    }
                    path.push_str(&members[index].key);
                }
                _ if schema.is_some() => path.push_str("[]"),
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
            .map(|(_, id)| self.path(id, None))
            .unwrap_or_default();
        if matches!(error.kind, ErrorKind::Unrepresentable) {
            return Error::internal(format!("{}：{path}", error.message));
        }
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
            Some(Failure::Mapping(detail)) => Error::internal(format!("{detail}：{path}")),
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
        if self.nodes.len() >= MAX_NODES {
            return self.broken(start, parent, "值的个数超过 200000");
        }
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
        // Jackson _checkMatchEnd 只检查下一码点，按 Character.isJavaIdentifierPart 判断。
        static IDENTIFIER_PART: std::sync::LazyLock<regex::bytes::Regex> =
            std::sync::LazyLock::new(|| {
                regex::bytes::Regex::new(
                    r"^[\p{L}\p{Nd}\p{Pc}\p{Sc}\p{Mn}\p{Mc}\p{Nl}\p{Cf}\x7f-\x9f]",
                )
                .expect("Java 标识符字符类别")
            });
        let follows_word = self
            .body
            .get(end..)
            .is_some_and(|tail| IDENTIFIER_PART.is_match(tail));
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

/// 各遍绑定共用的信息：按类型位置（[`Doc::path`] 的 `schema` 形式）记下的转换，以及当作结构体绑定过的对象。
struct Shared {
    /// 可空字段按 null 处理的位置。
    learned: RefCell<HashMap<String, Target>>,
    /// 重复的键绑定成标量的位置，以及是否在 `Option` 里。
    scalars: RefCell<HashMap<String, (Scalar, bool)>>,
    /// 按节点编号：当作结构体绑定过的对象（重复的键要单独判定，类型位置的键用字段名）。
    structs: RefCell<Vec<bool>>,
    /// 各遍绑定进入值的次数合计，单测据此核对工作量。
    visits: Cell<usize>,
}

impl Shared {
    fn new(nodes: usize) -> Self {
        Self {
            learned: RefCell::default(),
            scalars: RefCell::default(),
            structs: RefCell::new(vec![false; nodes]),
            visits: Cell::new(0),
        }
    }

    fn is_struct(&self, id: Id) -> bool {
        self.structs.borrow()[id]
    }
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
    /// Rust 的目标类型放不下（Java 照收），按系统异常报，带字段路径。
    Unrepresentable,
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
        let visits = &self.pass.shared.visits;
        visits.set(visits.get() + 1);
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
                kind: ErrorKind::Retry(self.pass.doc.path(self.id, Some(self.pass.shared)), target),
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
        match learned.get(&self.pass.doc.path(self.id, Some(self.pass.shared))) {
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
            let path = self.pass.doc.path(self.id, Some(self.pass.shared));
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
        let visits = &self.pass.shared.visits;
        visits.set(visits.get() + 1);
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

    /// 用 `serde_json` 按这个值的请求体原文反序列化（枚举）。
    fn json_text(&self) -> std::result::Result<&'a [u8], BindError> {
        let node = self.node();
        if node.broken {
            return Err(self.pass.stream_error(self.id));
        }
        Ok(&self.pass.doc.body[node.start..node.end])
    }

    /// 其中出现流错误的容器在出错前已读到的部分，交给按原文判定的字段（`web::jackson`）：对象为 `{}`（这些字段
    /// 按起始记号判定对象），数组为出错前读完的成员，出错的成员是容器时以空的同类容器结尾。
    fn read_prefix(&self) -> String {
        let doc = self.pass.doc;
        let Kind::Array(items) = &self.node().kind else {
            return "{}".to_owned();
        };
        let mut text = String::from("[");
        for (index, &item) in items.iter().enumerate() {
            let child = &doc.nodes[item];
            let piece = match &child.kind {
                Kind::Broken => break,
                Kind::Object(_) if child.broken => "{}",
                Kind::Array(_) if child.broken => "[]",
                _ => match std::str::from_utf8(&doc.body[child.start..child.end]) {
                    Ok(piece) => piece,
                    Err(_) => break,
                },
            };
            if index > 0 {
                text.push(',');
            }
            text.push_str(piece);
            if child.broken {
                break;
            }
        }
        text.push(']');
        text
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

    /// 这个容器要绑定的成员下标：被强制时只有一个；结构体跳过被覆盖的键（之后单独判定），`Map`、通用 JSON 值
    /// 与数组按出现顺序全部交出。
    fn view(&self, len: usize) -> Vec<usize> {
        if let Some(&index) = self.pass.forced.get(&self.id) {
            return vec![index];
        }
        match &self.node().kind {
            Kind::Object(members) if self.pass.shared.is_struct(self.id) => {
                (0..len).filter(|&i| !members[i].shadowed).collect()
            }
            _ => (0..len).collect(),
        }
    }

    /// 对象、`Map`（`deserialize_map`）与结构体（`deserialize_struct`）。结构体记下所在对象，它里面重复的键之后
    /// 单独判定，类型位置的键用字段名；`Map` 的成员全部交出。
    fn object<V: Visitor<'a>>(
        self,
        visitor: V,
        is_struct: bool,
    ) -> std::result::Result<V::Value, BindError> {
        self.enter(|de| match &de.node().kind {
            Kind::Object(members) => {
                if is_struct {
                    de.pass.shared.structs.borrow_mut()[de.id] = true;
                }
                visitor.visit_map(Map::new(de, members))
            }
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

    /// 成员绑定的结果：失败时标上这个成员；成功但其中仍有流错误时报出（按原文判定的字段只拿到出错前的部分，
    /// 见 `deserialize_newtype_struct`）。
    ///
    /// 不内联：调用方随嵌套递归，合并在这里能少占每一层的栈帧（未优化构建下尤其明显）。
    #[inline(never)]
    fn settle<T>(
        &self,
        result: std::result::Result<T, BindError>,
    ) -> std::result::Result<T, BindError> {
        match result {
            Ok(_) if self.node().broken => Err(self.locate(self.pass.stream_error(self.id))),
            Ok(value) => Ok(value),
            Err(error) => Err(self.locate(error)),
        }
    }
}

/// 通用 JSON 值里的数字。与 `serde_json::Value` 相同：`i64`、`u64` 以内的整数精确保存，其余按 f64；超出 f64
/// 范围的放不下，报系统异常（Java 为 `BigInteger` 或 `Double` 无穷大，照收，见 `DIFF.md`）。
///
/// 单独成函数、不内联：`deserialize_any` 随数组、对象嵌套递归，分支里的局部变量会加大每一层的栈帧。
#[inline(never)]
fn any_number<'a, V: Visitor<'a>>(
    text: &str,
    float: bool,
    visitor: V,
) -> std::result::Result<V::Value, BindError> {
    if !float {
        if let Ok(value) = text.parse::<i64>() {
            return visitor.visit_i64(value);
        }
        if let Ok(value) = text.parse::<u64>() {
            return visitor.visit_u64(value);
        }
    }
    match text.parse::<f64>() {
        Ok(value) if value.is_finite() => visitor.visit_f64(value),
        _ => Err(BindError {
            message: "JSON 数字超出 f64 范围".to_owned(),
            kind: ErrorKind::Unrepresentable,
            at: None,
        }),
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
            Kind::Number { text, float } => any_number(text, *float, visitor),
            Kind::Array(items) => visitor.visit_seq(Seq::new(de, items)),
            // 通用 JSON 值：重复的键逐个交出，值取最后一次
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
                if !de.node().broken {
                    let mut json = serde_json::Deserializer::from_slice(de.json_text()?);
                    return (&mut json)
                        .deserialize_newtype_struct(name, visitor)
                        .map_err(|error| json_error(&error));
                }
                // 值里其后出现流错误：只交出错前读到的部分（按 serde_json 私有的 `RawValue` 协议，单键映射，
                // 值为原文），字段据此报的错误先于流错误；字段通过时由所在容器的 `settle` 报流错误
                visitor.visit_map(de::value::MapDeserializer::new(std::iter::once((
                    RAW_VALUE_TOKEN,
                    de.read_prefix(),
                ))))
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
        self.object(visitor, false)
    }

    fn deserialize_struct<V: Visitor<'a>>(
        self,
        _name: &'static str,
        _fields: &'static [&'static str],
        visitor: V,
    ) -> std::result::Result<V::Value, BindError> {
        self.object(visitor, true)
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
                child.settle(seed.deserialize(child)).map(Some)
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
        child.settle(seed.deserialize(child))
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

    use crate::common::exception::Error;
    use crate::web::parse_json_body;

    /// 对照用例与 Java 结果：`tests/fixtures/web/JacksonBindingProbe.java` 在 JDK 17.0.17 + Jackson 2.21.4 下生成。
    const CASES: &str = include_str!(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/web/jackson-binding.cases"
    ));
    const JAVA: &str = include_str!(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/web/jackson-binding.java.out"
    ));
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
            "map-huge-int",
            "500",
            "通用 JSON 值放不下超出 f64 范围的整数（Java BigInteger）",
        ),
        (
            "map-huge-float",
            "500",
            "通用 JSON 值放不下超出 f64 范围的小数（Java Double 无穷大）",
        ),
        (
            "map-dup-order",
            "200 deptId=null sort=null enabled=null name=null ids=null tags=null child=null children=null m={a=2, b=3}",
            "通用 JSON 对象按键名排序（Java LinkedHashMap 按首次出现），值同为最后一次",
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

    #[test]
    fn literal_rejects_trailing_identifier_characters() {
        for body in ["true中", "falsex", "null１", "true_"] {
            assert_eq!(parse(body), "500", "{body}");
        }
        assert_eq!(parse("true。"), parse("true"));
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

    /// 值的个数上限：正好 `MAX_NODES` 个照常绑定，再多一个在读到该处时报系统异常，之前的绑定错误优先。
    #[test]
    fn node_limit() {
        let ones = |count: usize| vec!["1"; count].join(",");
        // 根对象、数组各算一个值
        let fits = format!(r#"{{"other":[{}]}}"#, ones(super::MAX_NODES - 2));
        assert!(parse(&fits).starts_with("200 "));
        let over = format!(r#"{{"other":[{}]}}"#, ones(super::MAX_NODES - 1));
        assert_eq!(parse(&over), "500");
        let over = format!(r#"{{"sort":"x","other":[{}]}}"#, ones(super::MAX_NODES));
        assert_eq!(parse(&over), "400 请求参数类型错误:x");
    }

    /// 树的内存上界：节点加成员不超过 128 字节，`MAX_NODES` 个值约 25 MB（另加带转义字符串的解码结果，
    /// 不超过请求体长度）。
    #[test]
    fn node_sizes() {
        let node = std::mem::size_of::<super::Node<'_>>();
        let member = std::mem::size_of::<super::Member<'_>>();
        assert!(node + member <= 128, "node {node} member {member}");
    }

    /// 绑定一次，返回是否成功、值的个数与各遍进入值的次数合计。
    fn stats<T: serde::de::DeserializeOwned>(body: &str) -> (bool, usize, usize) {
        let doc = super::Doc::parse(body.as_bytes());
        let shared = super::Shared::new(doc.nodes.len());
        let (value, error) = super::bind_doc::<T>(&doc, &shared);
        (
            value.is_some() && error.is_none(),
            doc.nodes.len(),
            shared.visits.get(),
        )
    }

    /// 字段对照 Java `CodegenUpdateReqVO`（只取绑定用到的形状）。
    #[allow(dead_code)]
    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct CodegenForm {
        table: Option<CodegenTable>,
        columns: Option<Vec<CodegenColumn>>,
    }

    #[allow(dead_code)]
    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct CodegenTable {
        id: Option<i64>,
        table_name: Option<String>,
        table_comment: Option<String>,
        module_name: Option<String>,
        business_name: Option<String>,
        class_name: Option<String>,
        author: Option<String>,
        template_type: Option<i32>,
        front_type: Option<i32>,
        scene: Option<i32>,
        parent_menu_id: Option<i64>,
        master_table_id: Option<i64>,
        sub_join_many: Option<bool>,
    }

    #[allow(dead_code)]
    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct CodegenColumn {
        id: Option<i64>,
        table_id: Option<i64>,
        column_name: Option<String>,
        data_type: Option<String>,
        column_comment: Option<String>,
        nullable: Option<bool>,
        primary_key: Option<bool>,
        ordinal_position: Option<i32>,
        java_type: Option<String>,
        java_field: Option<String>,
        dict_type: Option<String>,
        example: Option<String>,
        create_operation: Option<bool>,
        list_operation_condition: Option<String>,
        html_type: Option<String>,
    }

    /// Java `PermissionAssignRoleMenuReqVO`。
    #[allow(dead_code)]
    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct AssignMenuForm {
        role_id: Option<i64>,
        menu_ids: Option<Vec<i64>>,
    }

    /// Java `SmsTemplateSendReqVO`。
    #[allow(dead_code)]
    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct TemplateSendForm {
        mobile: Option<String>,
        template_code: Option<String>,
        template_params: Option<BTreeMap<String, Value>>,
    }

    /// 代码生成保存：管理端表单把未选的编号提交成 `""`（按 null 处理，每个类型位置重来一次）；`duplicated` 时每列
    /// 带一个重复的标量键与一个重复的未知对象，表定义整体重复一次（客户端合并配置时可能出现）。
    fn codegen_body(columns: usize, duplicated: bool) -> String {
        let table = r#"{"id":1,"tableName":"demo","tableComment":"示例","moduleName":"infra","businessName":"demo","className":"Demo","author":"芋道源码","templateType":1,"frontType":20,"scene":1,"parentMenuId":"","masterTableId":"","subJoinMany":false}"#;
        let column = |index: usize| {
            let extra = if duplicated {
                r#","columnComment":"重复","ext":{"a":1},"ext":{"a":[1,2]}"#
            } else {
                ""
            };
            format!(
                r#"{{"id":{index},"tableId":1,"columnName":"col_{index}","dataType":"varchar","columnComment":"字段{index}","nullable":true,"primaryKey":false,"ordinalPosition":{index},"javaType":"String","javaField":"col{index}","dictType":"","example":"","createOperation":true,"listOperationCondition":"=","htmlType":"input"{extra}}}"#
            )
        };
        let columns = (0..columns).map(column).collect::<Vec<_>>().join(",");
        if duplicated {
            format!(r#"{{"table":{table},"columns":[{columns}],"table":{table}}}"#)
        } else {
            format!(r#"{{"table":{table},"columns":[{columns}]}}"#)
        }
    }

    fn assign_menu_body(menus: usize) -> String {
        let ids = (1..=menus).map(|id| id.to_string()).collect::<Vec<_>>();
        format!(r#"{{"roleId":3,"menuIds":[{}]}}"#, ids.join(","))
    }

    /// 模板参数里有字符串、数字、数组与对象，末尾重复几个键（取最后一次）。
    fn template_send_body(params: usize) -> String {
        let mut members = (0..params)
            .map(|index| match index % 4 {
                0 => format!(r#""p{index}":"值{index}""#),
                1 => format!(r#""p{index}":{index}"#),
                2 => format!(r#""p{index}":[{index},"{index}"]"#),
                _ => format!(r#""p{index}":{{"k":{index},"v":"x"}}"#),
            })
            .collect::<Vec<_>>();
        members.extend((0..3).map(|index| format!(r#""p{index}":"覆盖""#)));
        format!(
            r#"{{"mobile":"15601691300","templateCode":"demo","templateParams":{{{}}}}}"#,
            members.join(",")
        )
    }

    /// 普通业务请求的工作量：各遍进入值的次数合计与值的个数之比不随请求变大而增长（实测，同时打印比值与耗时）。
    #[test]
    fn work_is_linear_for_business_bodies() {
        let mut report = Vec::new();
        let mut check = |name: &str,
                         sizes: &[usize],
                         run: &dyn Fn(usize) -> (bool, usize, usize)| {
            let mut ratios = Vec::new();
            for &size in sizes {
                let started = std::time::Instant::now();
                let (ok, nodes, visits) = run(size);
                let elapsed = started.elapsed();
                assert!(ok, "{name} {size}");
                let ratio = visits as f64 / nodes as f64;
                report.push(format!(
                    "{name} size={size} nodes={nodes} visits={visits} ratio={ratio:.3} elapsed={elapsed:?}"
                ));
                ratios.push(ratio);
            }
            // 比值约为遍数：主遍加每个收到 `""` 的可空类型位置重来一遍（代码生成语料有 2 个），重复的复合成员
            // 只沿路径重绑自己的子树，摊到每个值上是常数
            let (first, last) = (ratios[0], ratios[ratios.len() - 1]);
            assert!(last <= 6.0, "{name}: {ratios:?}");
            assert!(last <= first + 0.05, "{name} 比值随请求增长：{ratios:?}");
        };
        check("codegen", &[50, 100, 200, 400], &|size| {
            stats::<CodegenForm>(&codegen_body(size, false))
        });
        check("codegen-duplicated", &[50, 100, 200, 400], &|size| {
            stats::<CodegenForm>(&codegen_body(size, true))
        });
        check("assign-menu", &[1000, 2000, 4000, 8000], &|size| {
            stats::<AssignMenuForm>(&assign_menu_body(size))
        });
        check("template-send", &[10, 100, 1000], &|size| {
            stats::<TemplateSendForm>(&template_send_body(size))
        });
        eprintln!("{}", report.join("\n"));
    }

    /// `Map` 与通用 JSON 值里的重复键逐个交给目标类型：先出现的那次出错照报，值取最后一次，不再单独重绑。
    #[test]
    fn map_duplicates_bind_in_order() {
        assert_eq!(
            parse(r#"{"m":{"a":{"x":1,"x":[2]},"a":3}}"#),
            format!("{ALL_NULL_PREFIX}m={{a=3}}")
        );
        assert_eq!(parse(r#"{"m":{"a":1e400,"a":1}}"#), "500");
        let (ok, nodes, visits) = stats::<TemplateSendForm>(
            r#"{"templateParams":{"a":{"k":1,"k":2},"a":{"k":3},"b":[1,{"c":1,"c":2}]}}"#,
        );
        assert!(ok);
        assert!(visits <= 2 * nodes, "nodes {nodes} visits {visits}");
    }

    const ALL_NULL_PREFIX: &str = "200 deptId=null sort=null enabled=null name=null ids=null tags=null child=null children=null ";
}
