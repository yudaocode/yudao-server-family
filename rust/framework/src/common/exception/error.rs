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

    pub fn internal(source: impl Into<Box<dyn std::error::Error + Send + Sync>>) -> Self {
        Self::Internal(source.into())
    }
}

impl From<sea_orm::DbErr> for Error {
    fn from(err: sea_orm::DbErr) -> Self {
        Self::internal(err)
    }
}

impl From<redis::RedisError> for Error {
    fn from(err: redis::RedisError) -> Self {
        Self::internal(err)
    }
}

impl From<sea_orm::TransactionError<Error>> for Error {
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
