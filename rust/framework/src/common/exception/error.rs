use std::borrow::Cow;

use super::error_code::{ErrorCode, global};

pub type Result<T, E = Error> = std::result::Result<T, E>;

#[derive(Debug, thiserror::Error)]
pub enum Error {
    /// 业务异常，对应 Java `ServiceException`：原样返回 `code` 与 `msg`。
    #[error("[{code}] {msg}")]
    Service { code: i32, msg: Cow<'static, str> },
    /// 系统异常，对应 Java `GlobalExceptionHandler#defaultExceptionHandler`：
    /// 对外只返回 500「系统异常」，原因写日志。
    #[error(transparent)]
    Internal(Box<dyn std::error::Error + Send + Sync>),
}

impl Error {
    pub fn service(error_code: ErrorCode) -> Self {
        Self::Service {
            code: error_code.code,
            msg: Cow::Borrowed(error_code.msg),
        }
    }

    /// 对应 Java `MissingServletRequestParameterException`：`请求参数缺失:{name}`。
    pub fn missing_param(name: &str) -> Self {
        Self::Service {
            code: global::BAD_REQUEST.code,
            msg: Cow::Owned(format!("请求参数缺失:{name}")),
        }
    }

    /// 带参数的错误码，对应 Java `ServiceExceptionUtil.exception(code, params...)`：
    /// 文案里的 `{}` 依次替换为参数。
    pub fn service_args(error_code: ErrorCode, args: &[&dyn std::fmt::Display]) -> Self {
        let mut msg = String::with_capacity(error_code.msg.len());
        let mut rest = error_code.msg;
        let mut args = args.iter();
        while let Some(index) = rest.find("{}") {
            msg.push_str(&rest[..index]);
            match args.next() {
                Some(arg) => msg.push_str(&arg.to_string()),
                None => msg.push_str("{}"),
            }
            rest = &rest[index + 2..];
        }
        msg.push_str(rest);
        Self::Service {
            code: error_code.code,
            msg: Cow::Owned(msg),
        }
    }

    /// 指定错误码数值和文案，对应 Java `ServiceExceptionUtil.exception0(code, msg)`。
    pub fn of(code: i32, msg: impl Into<Cow<'static, str>>) -> Self {
        Self::Service {
            code,
            msg: msg.into(),
        }
    }

    /// `code` 400，文案原样给出（类型错误、请求类型不正确等）。
    pub fn bad_request(msg: String) -> Self {
        Self::Service {
            code: global::BAD_REQUEST.code,
            msg: Cow::Owned(msg),
        }
    }

    /// 对应 Java 校验失败：`请求参数不正确:{message}`。
    pub fn invalid_param(message: &str) -> Self {
        Self::bad_request(format!("请求参数不正确:{message}"))
    }

    /// 业务错误码（用于测试断言和日志）；系统异常返回 500。
    pub fn code(&self) -> i32 {
        match self {
            Self::Service { code, .. } => *code,
            Self::Internal(_) => global::INTERNAL_SERVER_ERROR.code,
        }
    }

    /// 系统异常；记下调用处（`?` 转换经 `From` 时为 `?` 所在处），供 API 错误日志的类名、文件名、方法名与行号。
    #[track_caller]
    pub fn internal(source: impl Into<Box<dyn std::error::Error + Send + Sync>>) -> Self {
        Self::Internal(Box::new(Located {
            source: source.into(),
            location: std::panic::Location::caller(),
            backtrace: std::backtrace::Backtrace::force_capture(),
        }))
    }
}

/// 系统异常的原因及其产生位置，对应 Java 异常栈顶的 `StackTraceElement`。
///
/// `Display`、`Debug` 与 `source()` 都透传原因，错误链与异常名不受包装影响。
pub struct Located {
    source: Box<dyn std::error::Error + Send + Sync>,
    location: &'static std::panic::Location<'static>,
    backtrace: std::backtrace::Backtrace,
}

/// 系统异常的产生位置：Rust 没有类，类名取函数所在的模块路径。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ErrorSite {
    pub class_name: String,
    pub file_name: String,
    pub method_name: String,
    pub line_number: i32,
}

impl Located {
    /// 调用处的模块路径与函数名从调用栈里按文件与行号匹配；匹配不到时（没有调试符号）模块路径按源文件推断。
    pub fn site(&self) -> ErrorSite {
        let file = self.location.file();
        let line = self.location.line();
        let symbol = frame_symbol(&self.backtrace.to_string(), file, line);
        let (class_name, method_name) = match symbol.as_deref().and_then(|s| s.rsplit_once("::")) {
            Some((module, function)) => (module.to_owned(), function.to_owned()),
            None => (module_of_file(file), "<unknown>".to_owned()),
        };
        ErrorSite {
            class_name,
            file_name: file.rsplit(['/', '\\']).next().unwrap_or(file).to_owned(),
            method_name,
            line_number: i32::try_from(line).unwrap_or(i32::MAX),
        }
    }
}

/// `std::backtrace::Backtrace` 文本里 `at <file>:<line>:<col>` 对应帧的函数路径，去掉闭包、泛型与哈希后缀。
///
/// 调试信息里的路径相对 crate 目录（`./src/...`），`Location::file()` 相对 workspace（`framework/src/...`），
/// 按路径后缀匹配。
fn frame_symbol(backtrace: &str, file: &str, line: u32) -> Option<String> {
    let file = file.replace('\\', "/");
    let line = line.to_string();
    let mut symbol: Option<&str> = None;
    for text in backtrace.lines() {
        let text = text.trim();
        if let Some(path) = text.strip_prefix("at ") {
            let mut parts = path.rsplitn(3, ':');
            let (_, at_line, at_file) = (parts.next(), parts.next(), parts.next());
            let at_file = at_file.unwrap_or_default().replace('\\', "/");
            let at_file = at_file.trim_start_matches("./");
            if at_line == Some(line.as_str()) && !at_file.is_empty() && same_source(&file, at_file)
            {
                return symbol.map(clean_symbol);
            }
        } else if let Some((index, name)) = text.split_once(": ")
            && index.chars().all(|c| c.is_ascii_digit())
        {
            symbol = Some(name);
        }
    }
    None
}

/// 一条路径是另一条按路径分段的后缀。
fn same_source(a: &str, b: &str) -> bool {
    let (long, short) = if a.len() >= b.len() { (a, b) } else { (b, a) };
    long == short || long.ends_with(&format!("/{short}"))
}

fn clean_symbol(symbol: &str) -> String {
    let mut symbol = symbol.trim();
    loop {
        if let Some(rest) = symbol.strip_suffix("::{{closure}}") {
            symbol = rest;
        } else if let Some((rest, _)) = symbol
            .rsplit_once("::{closure#")
            .filter(|(_, tail)| tail.ends_with('}') && !tail.contains("::"))
        {
            symbol = rest;
        } else if let Some((rest, _)) = symbol
            .rsplit_once("::<")
            .filter(|(_, tail)| tail.ends_with('>') && !tail.contains("::{"))
        {
            symbol = rest;
        } else if let Some((rest, hash)) = symbol.rsplit_once("::h")
            && hash.len() == 16
            && hash.chars().all(|c| c.is_ascii_hexdigit())
        {
            symbol = rest;
        } else {
            return symbol.to_owned();
        }
    }
}

/// `infra/src/config/service.rs` → `infra::config::service`（`src`、`mod.rs`、`lib.rs` 不计入）。
fn module_of_file(file: &str) -> String {
    let path = file.strip_suffix(".rs").unwrap_or(file);
    path.split(['/', '\\'])
        .filter(|part| !matches!(*part, "" | "." | "src" | "mod" | "lib"))
        .collect::<Vec<_>>()
        .join("::")
}

impl std::fmt::Debug for Located {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        std::fmt::Debug::fmt(&self.source, f)
    }
}

impl std::fmt::Display for Located {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        std::fmt::Display::fmt(&self.source, f)
    }
}

impl std::error::Error for Located {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        self.source.source()
    }
}

impl From<sea_orm::DbErr> for Error {
    #[track_caller]
    fn from(err: sea_orm::DbErr) -> Self {
        Self::internal(err)
    }
}

impl From<redis::RedisError> for Error {
    #[track_caller]
    fn from(err: redis::RedisError) -> Self {
        Self::internal(err)
    }
}

impl From<sea_orm::TransactionError<Error>> for Error {
    #[track_caller]
    fn from(err: sea_orm::TransactionError<Error>) -> Self {
        match err {
            sea_orm::TransactionError::Connection(err) => Self::internal(err),
            sea_orm::TransactionError::Transaction(err) => err,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{Error, ErrorCode};

    #[test]
    fn service_args_fill_placeholders() {
        let error = Error::service_args(
            ErrorCode::new(1, "名字为【{}】的租户已过期，编号 {}"),
            &[&"芋道", &7],
        );
        assert_eq!(error.to_string(), "[1] 名字为【芋道】的租户已过期，编号 7");
    }
}
