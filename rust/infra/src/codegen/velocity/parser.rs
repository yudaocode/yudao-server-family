//! 模板解析：把 Velocity 2.4 模板文本解析成语法树。
//!
//! 空白处理对应 Velocity 默认的 `space.gobbling=lines`，规则按 Velocity 2.4.1 实测确定：
//!
//! - 「行首状态」：模板开头或换行之后为真；遇到非空白文本、引用、原样输出块时变为假；指令和空白不改变它。
//! - 处于行首状态时，指令前面（本行内）的空格与制表符被丢弃。
//! - `#if(...)`、`#elseif(...)`、`#else`、`#foreach(...)`、`#macro(...)` 之后如果紧跟「空白 + 换行」，
//!   这段空白和换行总是被吞掉。
//! - `#end` 之后的「空白 + 换行」只在对应的开始指令处于行首状态时被吞掉。
//! - `#set`、宏调用、`#parse`、`#break` 之后的「空白 + 换行」只在该指令自身处于行首状态时被吞掉。
//! - `##` 行注释连同行尾换行一起去掉，但它前面的缩进保留；`#[[...]]#` 原样输出。
//! - 未识别的 `#word`（如 Vue 的 `#default`）按普通文本输出。

use std::collections::HashMap;

/// 语法树节点。
#[derive(Debug)]
pub(crate) enum Node {
    Text(String),
    Ref(Reference),
    If {
        branches: Vec<(Expr, Vec<Node>)>,
        otherwise: Option<Vec<Node>>,
    },
    Foreach {
        var: String,
        iterable: Expr,
        body: Vec<Node>,
    },
    Set {
        var: String,
        value: Expr,
    },
    Parse(Expr),
    Call {
        name: String,
        args: Vec<Expr>,
        source: String,
    },
    Break,
}

/// 引用：`$a.b.c(x)`、`${a}`、`$!a`。
#[derive(Debug)]
pub(crate) struct Reference {
    pub silent: bool,
    pub root: String,
    pub parts: Vec<Part>,
    pub alternate: Option<Box<Expr>>,
    /// 原文，值为 null 时原样输出。
    pub source: String,
}

#[derive(Debug)]
pub(crate) enum Part {
    Prop(String),
    Method(String, Vec<Expr>),
    Index(Expr),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum BinOp {
    Or,
    And,
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
    Add,
    Sub,
    Mul,
    Div,
    Mod,
}

#[derive(Debug)]
pub(crate) enum Expr {
    Ref(Reference),
    Str(String),
    /// 双引号字符串里含 `$` 或 `#`，求值时按模板渲染。
    Interp(Vec<Node>),
    Int(i64),
    Bool(bool),
    List(Vec<Expr>),
    Range(Box<Expr>, Box<Expr>),
    /// 映射字面量：只做语法解析，模板未使用，求值时报错。
    Map,
    Not(Box<Expr>),
    Neg(Box<Expr>),
    Bin(BinOp, Box<Expr>, Box<Expr>),
}

/// 宏定义。
#[derive(Debug)]
pub(crate) struct Macro {
    pub params: Vec<String>,
    pub body: Vec<Node>,
}

/// 解析后的模板。
#[derive(Debug)]
pub(crate) struct Template {
    pub nodes: Vec<Node>,
    pub macros: HashMap<String, Macro>,
}

/// 块的结束方式。
enum Stop {
    Eof,
    End,
    Else,
    ElseIf(Expr),
}

pub(crate) fn parse(name: &str, text: &str) -> Result<Template, String> {
    let mut parser = Parser {
        src: text.chars().collect(),
        pos: 0,
        line_start: true,
        macros: HashMap::new(),
    };
    let (nodes, stop) = parser
        .parse_nodes()
        .map_err(|error| format!("{name}: {error}"))?;
    if !matches!(stop, Stop::Eof) {
        return Err(format!("{name}: 多余的 #end/#else"));
    }
    Ok(Template {
        nodes,
        macros: parser.macros,
    })
}

struct Parser {
    src: Vec<char>,
    pos: usize,
    line_start: bool,
    macros: HashMap<String, Macro>,
}

fn is_ident_start(c: Option<char>) -> bool {
    c.is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
}

fn is_ident_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}

/// 去掉本行（最后一个换行之后）末尾的空格与制表符。
fn strip_line_tail(text: &mut String) {
    let trimmed = text.trim_end_matches([' ', '\t']).len();
    text.truncate(trimmed);
}

impl Parser {
    fn peek(&self) -> Option<char> {
        self.src.get(self.pos).copied()
    }

    fn peek_at(&self, offset: usize) -> Option<char> {
        self.src.get(self.pos + offset).copied()
    }

    fn slice(&self, start: usize, end: usize) -> String {
        self.src[start..end].iter().collect()
    }

    fn error(&self, message: &str) -> String {
        let line = self.src[..self.pos.min(self.src.len())]
            .iter()
            .filter(|c| **c == '\n')
            .count()
            + 1;
        format!("第 {line} 行：{message}")
    }

    fn read_ident(&mut self) -> String {
        let start = self.pos;
        while self.peek().is_some_and(is_ident_char) {
            self.pos += 1;
        }
        self.slice(start, self.pos)
    }

    /// 吞掉「空白 + 换行」；没有换行时不动。
    fn consume_postfix(&mut self) {
        let mut cursor = self.pos;
        while matches!(self.src.get(cursor), Some(' ' | '\t')) {
            cursor += 1;
        }
        match self.src.get(cursor) {
            Some('\n') => {
                self.pos = cursor + 1;
                self.line_start = true;
            }
            Some('\r') if self.src.get(cursor + 1) == Some(&'\n') => {
                self.pos = cursor + 2;
                self.line_start = true;
            }
            _ => {}
        }
    }

    fn push_text_char(&mut self, text: &mut String, c: char) {
        text.push(c);
        match c {
            '\n' => self.line_start = true,
            ' ' | '\t' | '\r' => {}
            _ => self.line_start = false,
        }
    }

    fn parse_nodes(&mut self) -> Result<(Vec<Node>, Stop), String> {
        let mut nodes = Vec::new();
        let mut text = String::new();
        let flush = |nodes: &mut Vec<Node>, text: &mut String| {
            if !text.is_empty() {
                nodes.push(Node::Text(std::mem::take(text)));
            }
        };
        while let Some(c) = self.peek() {
            match c {
                '#' => {
                    if let Some(stop) = self.directive(&mut nodes, &mut text, &flush)? {
                        flush(&mut nodes, &mut text);
                        return Ok((nodes, stop));
                    }
                }
                '$' => match self.reference()? {
                    Some(reference) => {
                        flush(&mut nodes, &mut text);
                        nodes.push(Node::Ref(reference));
                        self.line_start = false;
                    }
                    None => {
                        self.pos += 1;
                        self.push_text_char(&mut text, '$');
                    }
                },
                _ => {
                    self.pos += 1;
                    self.push_text_char(&mut text, c);
                }
            }
        }
        flush(&mut nodes, &mut text);
        Ok((nodes, Stop::Eof))
    }

    /// 处理 `#` 开头的内容；返回 `Some` 表示遇到块结束（`#end`/`#else`/`#elseif`）。
    fn directive(
        &mut self,
        nodes: &mut Vec<Node>,
        text: &mut String,
        flush: &dyn Fn(&mut Vec<Node>, &mut String),
    ) -> Result<Option<Stop>, String> {
        let start = self.pos;
        match self.peek_at(1) {
            Some('#') => {
                // 注释前的缩进属于上一行（注释吞掉了换行），先落成节点，避免被下一行指令的前导空白处理去掉
                flush(nodes, text);
                while let Some(c) = self.peek() {
                    self.pos += 1;
                    if c == '\n' {
                        self.line_start = true;
                        break;
                    }
                }
                return Ok(None);
            }
            Some('*') => {
                self.pos += 2;
                while self.pos < self.src.len() {
                    if self.peek() == Some('*') && self.peek_at(1) == Some('#') {
                        self.pos += 2;
                        return Ok(None);
                    }
                    self.pos += 1;
                }
                return Err(self.error("块注释没有结束"));
            }
            Some('[') if self.peek_at(2) == Some('[') => {
                self.pos += 3;
                while self.pos < self.src.len() {
                    if self.peek() == Some(']')
                        && self.peek_at(1) == Some(']')
                        && self.peek_at(2) == Some('#')
                    {
                        self.pos += 3;
                        return Ok(None);
                    }
                    let c = self.src[self.pos];
                    self.pos += 1;
                    self.push_text_char(text, c);
                }
                return Err(self.error("#[[ 没有结束"));
            }
            _ => {}
        }
        // 指令名：#name 或 #{name}
        self.pos += 1;
        let braced = self.peek() == Some('{');
        if braced {
            self.pos += 1;
        }
        if !is_ident_start(self.peek()) {
            self.pos = start + 1;
            self.push_text_char(text, '#');
            return Ok(None);
        }
        let name = self.read_ident();
        if braced {
            if self.peek() != Some('}') {
                self.pos = start + 1;
                self.push_text_char(text, '#');
                return Ok(None);
            }
            self.pos += 1;
        }
        let known = matches!(
            name.as_str(),
            "if" | "elseif" | "else" | "end" | "foreach" | "set" | "parse" | "macro" | "break"
        );
        let is_call = !known && self.looking_at_args() && self.is_macro_candidate(&name);
        if !known && !is_call {
            self.pos = start + 1;
            self.push_text_char(text, '#');
            return Ok(None);
        }
        let at_line_start = self.line_start;
        if at_line_start {
            strip_line_tail(text);
        }
        flush(nodes, text);
        match name.as_str() {
            "end" => Ok(Some(Stop::End)),
            "else" => Ok(Some(Stop::Else)),
            "elseif" => {
                let cond = self.paren_expr()?;
                Ok(Some(Stop::ElseIf(cond)))
            }
            "if" => {
                let cond = self.paren_expr()?;
                self.consume_postfix();
                let mut branches = Vec::new();
                let mut otherwise = None;
                let mut current = cond;
                loop {
                    let (body, stop) = self.parse_nodes()?;
                    match stop {
                        Stop::ElseIf(next) => {
                            branches.push((std::mem::replace(&mut current, next), body));
                            self.consume_postfix();
                        }
                        Stop::Else => {
                            branches
                                .push((std::mem::replace(&mut current, Expr::Bool(false)), body));
                            self.consume_postfix();
                            let (body, stop) = self.parse_nodes()?;
                            if !matches!(stop, Stop::End) {
                                return Err(self.error("#else 之后缺少 #end"));
                            }
                            otherwise = Some(body);
                            break;
                        }
                        Stop::End => {
                            branches
                                .push((std::mem::replace(&mut current, Expr::Bool(false)), body));
                            break;
                        }
                        Stop::Eof => return Err(self.error("#if 缺少 #end")),
                    }
                }
                if at_line_start {
                    self.consume_postfix();
                }
                nodes.push(Node::If {
                    branches,
                    otherwise,
                });
                Ok(None)
            }
            "foreach" => {
                self.expect_open()?;
                self.skip_ws();
                let var = self.var_name()?;
                self.skip_ws();
                if self.read_ident() != "in" {
                    return Err(self.error("#foreach 缺少 in"));
                }
                let iterable = self.expr()?;
                self.expect_close()?;
                self.consume_postfix();
                let (body, stop) = self.parse_nodes()?;
                if !matches!(stop, Stop::End) {
                    return Err(self.error("#foreach 缺少 #end"));
                }
                if at_line_start {
                    self.consume_postfix();
                }
                nodes.push(Node::Foreach {
                    var,
                    iterable,
                    body,
                });
                Ok(None)
            }
            "macro" => {
                self.expect_open()?;
                self.skip_ws();
                let macro_name = self.read_ident();
                if macro_name.is_empty() {
                    return Err(self.error("#macro 缺少名称"));
                }
                let mut params = Vec::new();
                loop {
                    self.skip_ws();
                    match self.peek() {
                        Some(',') => self.pos += 1,
                        Some(')') => {
                            self.pos += 1;
                            break;
                        }
                        Some('$') => params.push(self.var_name()?),
                        _ => return Err(self.error("#macro 参数不正确")),
                    }
                }
                self.consume_postfix();
                let (body, stop) = self.parse_nodes()?;
                if !matches!(stop, Stop::End) {
                    return Err(self.error("#macro 缺少 #end"));
                }
                if at_line_start {
                    self.consume_postfix();
                }
                self.macros.insert(macro_name, Macro { params, body });
                Ok(None)
            }
            "set" => {
                self.expect_open()?;
                self.skip_ws();
                let var = self.var_name()?;
                self.skip_ws();
                if self.peek() != Some('=') {
                    return Err(self.error("#set 缺少 ="));
                }
                self.pos += 1;
                let value = self.expr()?;
                self.expect_close()?;
                if at_line_start {
                    self.consume_postfix();
                }
                nodes.push(Node::Set { var, value });
                Ok(None)
            }
            "parse" => {
                let path = self.paren_expr()?;
                if at_line_start {
                    self.consume_postfix();
                }
                nodes.push(Node::Parse(path));
                Ok(None)
            }
            "break" => {
                if at_line_start {
                    self.consume_postfix();
                }
                nodes.push(Node::Break);
                Ok(None)
            }
            _ => {
                let args = self.macro_args()?;
                let source = self.slice(start, self.pos);
                if at_line_start {
                    self.consume_postfix();
                }
                nodes.push(Node::Call { name, args, source });
                Ok(None)
            }
        }
    }

    /// 宏调用要求名字后紧跟 `(`（允许空格）。
    fn looking_at_args(&self) -> bool {
        let mut cursor = self.pos;
        while matches!(self.src.get(cursor), Some(' ' | '\t')) {
            cursor += 1;
        }
        self.src.get(cursor) == Some(&'(')
    }

    /// 已定义的宏名才按宏调用解析，避免把前端代码里的 `#xxx(` 当成宏。
    fn is_macro_candidate(&self, name: &str) -> bool {
        self.macros.contains_key(name)
    }

    fn skip_ws(&mut self) {
        while self.peek().is_some_and(char::is_whitespace) {
            self.pos += 1;
        }
    }

    fn expect_open(&mut self) -> Result<(), String> {
        while matches!(self.peek(), Some(' ' | '\t')) {
            self.pos += 1;
        }
        if self.peek() != Some('(') {
            return Err(self.error("指令缺少 ("));
        }
        self.pos += 1;
        Ok(())
    }

    fn expect_close(&mut self) -> Result<(), String> {
        self.skip_ws();
        if self.peek() != Some(')') {
            return Err(self.error("指令缺少 )"));
        }
        self.pos += 1;
        Ok(())
    }

    fn paren_expr(&mut self) -> Result<Expr, String> {
        self.expect_open()?;
        let expr = self.expr()?;
        self.expect_close()?;
        Ok(expr)
    }

    /// `$name` 或 `${name}`，返回变量名。
    fn var_name(&mut self) -> Result<String, String> {
        if self.peek() != Some('$') {
            return Err(self.error("需要变量"));
        }
        self.pos += 1;
        if self.peek() == Some('!') {
            self.pos += 1;
        }
        let braced = self.peek() == Some('{');
        if braced {
            self.pos += 1;
        }
        if !is_ident_start(self.peek()) {
            return Err(self.error("变量名不正确"));
        }
        let name = self.read_ident();
        if braced {
            if self.peek() != Some('}') {
                return Err(self.error("变量缺少 }"));
            }
            self.pos += 1;
        }
        Ok(name)
    }

    fn macro_args(&mut self) -> Result<Vec<Expr>, String> {
        self.expect_open()?;
        let mut args = Vec::new();
        loop {
            self.skip_ws();
            match self.peek() {
                Some(')') => {
                    self.pos += 1;
                    return Ok(args);
                }
                Some(',') => self.pos += 1,
                None => return Err(self.error("宏调用缺少 )")),
                _ => args.push(self.primary()?),
            }
        }
    }

    /// 解析文本中的引用；不是合法引用时返回 `None`（`$` 按文本输出）。
    fn reference(&mut self) -> Result<Option<Reference>, String> {
        let start = self.pos;
        self.pos += 1;
        let silent = self.peek() == Some('!');
        if silent {
            self.pos += 1;
        }
        let formal = self.peek() == Some('{');
        if formal {
            self.pos += 1;
        }
        // `${$name}`：Velocity 把 `$name` 整体当作变量名，永远取不到值
        let dollar_name = formal && self.peek() == Some('$') && is_ident_start(self.peek_at(1));
        if dollar_name {
            self.pos += 1;
        }
        if !is_ident_start(self.peek()) {
            self.pos = start;
            return Ok(None);
        }
        let ident = self.read_ident();
        let root = if dollar_name {
            format!("${ident}")
        } else {
            ident
        };
        let mut parts = Vec::new();
        loop {
            if self.peek() == Some('.') && is_ident_start(self.peek_at(1)) {
                self.pos += 1;
                let name = self.read_ident();
                if self.peek() == Some('(') {
                    let save = self.pos;
                    match self.call_args() {
                        Ok(args) => parts.push(Part::Method(name, args)),
                        Err(_) => {
                            self.pos = save;
                            parts.push(Part::Prop(name));
                            break;
                        }
                    }
                } else {
                    parts.push(Part::Prop(name));
                }
            } else if self.peek() == Some('[') {
                let save = self.pos;
                self.pos += 1;
                let index = self.expr().and_then(|expr| {
                    self.skip_ws();
                    if self.peek() == Some(']') {
                        self.pos += 1;
                        Ok(expr)
                    } else {
                        Err(String::new())
                    }
                });
                match index {
                    Ok(expr) => parts.push(Part::Index(expr)),
                    Err(_) => {
                        self.pos = save;
                        break;
                    }
                }
            } else {
                break;
            }
        }
        let mut alternate = None;
        if formal {
            if self.peek() == Some('|') {
                self.pos += 1;
                alternate = Some(Box::new(self.expr()?));
                self.skip_ws();
            }
            if self.peek() != Some('}') {
                self.pos = start;
                return Ok(None);
            }
            self.pos += 1;
        }
        Ok(Some(Reference {
            silent,
            root,
            parts,
            alternate,
            source: self.slice(start, self.pos),
        }))
    }

    fn call_args(&mut self) -> Result<Vec<Expr>, String> {
        self.pos += 1; // (
        let mut args = Vec::new();
        self.skip_ws();
        if self.peek() == Some(')') {
            self.pos += 1;
            return Ok(args);
        }
        loop {
            args.push(self.expr()?);
            self.skip_ws();
            match self.peek() {
                Some(',') => self.pos += 1,
                Some(')') => {
                    self.pos += 1;
                    return Ok(args);
                }
                _ => return Err(self.error("方法参数不正确")),
            }
        }
    }

    // ========== 表达式 ==========

    fn expr(&mut self) -> Result<Expr, String> {
        self.or_expr()
    }

    /// 读运算符（符号或单词形式），匹配时前进。
    fn eat_op(&mut self, symbols: &[&str], words: &[&str]) -> Option<String> {
        self.skip_ws();
        for symbol in symbols {
            let chars: Vec<char> = symbol.chars().collect();
            if self.src[self.pos..].starts_with(&chars) {
                // `!=` 不是 `!`，`<=` 不是 `<`，`==` 不是 `=`
                let next = self.src.get(self.pos + chars.len()).copied();
                if (*symbol == "<" || *symbol == ">" || *symbol == "!") && next == Some('=') {
                    continue;
                }
                self.pos += chars.len();
                return Some((*symbol).to_owned());
            }
        }
        if is_ident_start(self.peek()) {
            let save = self.pos;
            let word = self.read_ident();
            if words.contains(&word.as_str()) {
                return Some(word);
            }
            self.pos = save;
        }
        None
    }

    fn or_expr(&mut self) -> Result<Expr, String> {
        let mut left = self.and_expr()?;
        while self.eat_op(&["||"], &["or"]).is_some() {
            let right = self.and_expr()?;
            left = Expr::Bin(BinOp::Or, Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn and_expr(&mut self) -> Result<Expr, String> {
        let mut left = self.eq_expr()?;
        while self.eat_op(&["&&"], &["and"]).is_some() {
            let right = self.eq_expr()?;
            left = Expr::Bin(BinOp::And, Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn eq_expr(&mut self) -> Result<Expr, String> {
        let mut left = self.rel_expr()?;
        while let Some(op) = self.eat_op(&["==", "!="], &["eq", "ne"]) {
            let op = if op == "==" || op == "eq" {
                BinOp::Eq
            } else {
                BinOp::Ne
            };
            let right = self.rel_expr()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn rel_expr(&mut self) -> Result<Expr, String> {
        let mut left = self.add_expr()?;
        while let Some(op) = self.eat_op(&["<=", ">=", "<", ">"], &["lt", "gt", "le", "ge"]) {
            let op = match op.as_str() {
                "<=" | "le" => BinOp::Le,
                ">=" | "ge" => BinOp::Ge,
                "<" | "lt" => BinOp::Lt,
                _ => BinOp::Gt,
            };
            let right = self.add_expr()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn add_expr(&mut self) -> Result<Expr, String> {
        let mut left = self.mul_expr()?;
        while let Some(op) = self.eat_op(&["+", "-"], &[]) {
            let op = if op == "+" { BinOp::Add } else { BinOp::Sub };
            let right = self.mul_expr()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn mul_expr(&mut self) -> Result<Expr, String> {
        let mut left = self.unary()?;
        while let Some(op) = self.eat_op(&["*", "/", "%"], &[]) {
            let op = match op.as_str() {
                "*" => BinOp::Mul,
                "/" => BinOp::Div,
                _ => BinOp::Mod,
            };
            let right = self.unary()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn unary(&mut self) -> Result<Expr, String> {
        if self.eat_op(&["!"], &["not"]).is_some() {
            return Ok(Expr::Not(Box::new(self.unary()?)));
        }
        self.skip_ws();
        if self.peek() == Some('-') && !self.peek_at(1).is_some_and(|c| c.is_ascii_digit()) {
            self.pos += 1;
            return Ok(Expr::Neg(Box::new(self.unary()?)));
        }
        self.primary()
    }

    fn primary(&mut self) -> Result<Expr, String> {
        self.skip_ws();
        match self.peek() {
            Some('$') => match self.reference()? {
                Some(reference) => Ok(Expr::Ref(reference)),
                None => Err(self.error("引用不正确")),
            },
            Some('"') => self.string_literal('"', true),
            Some('\'') => self.string_literal('\'', false),
            Some('(') => {
                self.pos += 1;
                let expr = self.expr()?;
                self.expect_close()?;
                Ok(expr)
            }
            Some('[') => {
                self.pos += 1;
                self.skip_ws();
                if self.peek() == Some(']') {
                    self.pos += 1;
                    return Ok(Expr::List(Vec::new()));
                }
                let first = self.expr()?;
                self.skip_ws();
                if self.peek() == Some('.') && self.peek_at(1) == Some('.') {
                    self.pos += 2;
                    let last = self.expr()?;
                    self.skip_ws();
                    if self.peek() != Some(']') {
                        return Err(self.error("范围缺少 ]"));
                    }
                    self.pos += 1;
                    return Ok(Expr::Range(Box::new(first), Box::new(last)));
                }
                let mut items = vec![first];
                loop {
                    self.skip_ws();
                    match self.peek() {
                        Some(',') => {
                            self.pos += 1;
                            items.push(self.expr()?);
                        }
                        Some(']') => {
                            self.pos += 1;
                            return Ok(Expr::List(items));
                        }
                        _ => return Err(self.error("列表缺少 ]")),
                    }
                }
            }
            Some('{') => {
                self.pos += 1;
                loop {
                    self.skip_ws();
                    match self.peek() {
                        Some('}') => {
                            self.pos += 1;
                            return Ok(Expr::Map);
                        }
                        Some(',') => self.pos += 1,
                        _ => {
                            self.expr()?;
                            self.skip_ws();
                            if self.peek() != Some(':') {
                                return Err(self.error("映射缺少 :"));
                            }
                            self.pos += 1;
                            self.expr()?;
                        }
                    }
                }
            }
            Some(c) if c.is_ascii_digit() || c == '-' => {
                let start = self.pos;
                self.pos += 1;
                while self.peek().is_some_and(|c| c.is_ascii_digit()) {
                    self.pos += 1;
                }
                let digits = self.slice(start, self.pos);
                digits
                    .parse::<i64>()
                    .map(Expr::Int)
                    .map_err(|_| self.error("数字不正确"))
            }
            Some(c) if c.is_ascii_alphabetic() => {
                let word = self.read_ident();
                match word.as_str() {
                    "true" => Ok(Expr::Bool(true)),
                    "false" => Ok(Expr::Bool(false)),
                    _ => Err(self.error("无法识别的单词")),
                }
            }
            _ => Err(self.error("表达式不正确")),
        }
    }

    /// 字符串字面量：两个连续引号表示一个引号；双引号字符串含 `$`/`#` 时按模板插值。
    fn string_literal(&mut self, quote: char, interpolate: bool) -> Result<Expr, String> {
        self.pos += 1;
        let mut value = String::new();
        loop {
            match self.peek() {
                None => return Err(self.error("字符串没有结束")),
                Some(c) if c == quote => {
                    if self.peek_at(1) == Some(quote) {
                        value.push(quote);
                        self.pos += 2;
                    } else {
                        self.pos += 1;
                        break;
                    }
                }
                Some(c) => {
                    value.push(c);
                    self.pos += 1;
                }
            }
        }
        if interpolate && (value.contains('$') || value.contains('#')) {
            let mut inner = Parser {
                src: value.chars().collect(),
                pos: 0,
                line_start: false,
                macros: HashMap::new(),
            };
            let (nodes, stop) = inner.parse_nodes()?;
            if !matches!(stop, Stop::Eof) {
                return Err(self.error("字符串里的指令不完整"));
            }
            return Ok(Expr::Interp(nodes));
        }
        Ok(Expr::Str(value))
    }
}
