//! 文件存储器配置，对应 Java `FileClientConfig` 各子类与 `FileStorageEnum`。
//!
//! 配置以 JSON 存在 `infra_file_config.config`，`@class` 为 Java 完整类名（兼容老包名：按最后一段类名识别）。

use serde::Serialize;
use serde_json::{Map, Value};
use validator::{Validate, ValidationErrors};
use yudao_framework::common::validation::{Violations, not_empty, url};
use yudao_framework::{Error, Result};

const CLASS_PREFIX: &str = "cn.iocoder.yudao.module.infra.framework.file.core.client";

/// `FileStorageEnum`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(in crate::file) enum Storage {
    Db,
    Local,
    Ftp,
    Sftp,
    S3,
}

impl Storage {
    pub(in crate::file) fn of(storage: i32) -> Option<Self> {
        match storage {
            1 => Some(Self::Db),
            10 => Some(Self::Local),
            11 => Some(Self::Ftp),
            12 => Some(Self::Sftp),
            20 => Some(Self::S3),
            _ => None,
        }
    }

    fn class(self) -> String {
        let suffix = match self {
            Self::Db => "db.DBFileClientConfig",
            Self::Local => "local.LocalFileClientConfig",
            Self::Ftp => "ftp.FtpFileClientConfig",
            Self::Sftp => "sftp.SftpFileClientConfig",
            Self::S3 => "s3.S3FileClientConfig",
        };
        format!("{CLASS_PREFIX}.{suffix}")
    }

    fn of_class(class: &str) -> Option<Self> {
        match class.rsplit('.').next()? {
            "DBFileClientConfig" => Some(Self::Db),
            "LocalFileClientConfig" => Some(Self::Local),
            "FtpFileClientConfig" => Some(Self::Ftp),
            "SftpFileClientConfig" => Some(Self::Sftp),
            "S3FileClientConfig" => Some(Self::S3),
            _ => None,
        }
    }
}

/// 存储配置。字段按 Java 声明顺序序列化，null 不输出（Jackson `NON_NULL`）。
/// `Debug` 手写，密码与密钥不进日志。
#[derive(Clone, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub(in crate::file) struct ClientConfig {
    #[serde(rename = "@class")]
    class: String,
    #[serde(skip)]
    pub(in crate::file) storage: Option<Storage>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) endpoint: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) base_path: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) domain: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) host: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) port: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) username: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) password: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) mode: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) bucket: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) access_key: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) access_secret: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) enable_path_style_access: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) enable_public_access: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(in crate::file) region: Option<String>,
}

impl std::fmt::Debug for ClientConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let secret = |value: &Option<String>| value.as_ref().map(|_| "***");
        f.debug_struct("ClientConfig")
            .field("storage", &self.storage)
            .field("endpoint", &self.endpoint)
            .field("base_path", &self.base_path)
            .field("domain", &self.domain)
            .field("host", &self.host)
            .field("port", &self.port)
            .field("username", &self.username)
            .field("password", &secret(&self.password))
            .field("mode", &self.mode)
            .field("bucket", &self.bucket)
            .field("access_key", &self.access_key)
            .field("access_secret", &secret(&self.access_secret))
            .field("enable_path_style_access", &self.enable_path_style_access)
            .field("enable_public_access", &self.enable_public_access)
            .field("region", &self.region)
            .finish()
    }
}

fn bad_json(field: &str) -> Error {
    Error::internal(format!("文件存储配置字段 {field} 的 JSON 类型不正确"))
}

/// Jackson 标量宽松转换：数字、布尔可转字符串。
fn string_field(map: &Map<String, Value>, field: &str) -> Result<Option<String>> {
    match map.get(field) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(value)) => Ok(Some(value.clone())),
        Some(Value::Number(value)) => Ok(Some(value.to_string())),
        Some(Value::Bool(value)) => Ok(Some(value.to_string())),
        Some(_) => Err(bad_json(field)),
    }
}

fn int_field(map: &Map<String, Value>, field: &str) -> Result<Option<i64>> {
    match map.get(field) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Number(value)) => value.as_i64().map(Some).ok_or_else(|| bad_json(field)),
        Some(Value::String(value)) if value.is_empty() => Ok(None),
        Some(Value::String(value)) => value.trim().parse().map(Some).map_err(|_| bad_json(field)),
        Some(_) => Err(bad_json(field)),
    }
}

fn bool_field(map: &Map<String, Value>, field: &str) -> Result<Option<bool>> {
    match map.get(field) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(value)) => Ok(Some(*value)),
        Some(Value::String(value)) if value.is_empty() => Ok(None),
        Some(Value::String(value)) => match value.as_str() {
            "true" => Ok(Some(true)),
            "false" => Ok(Some(false)),
            _ => Err(bad_json(field)),
        },
        Some(Value::Number(value)) => Ok(Some(value.as_i64() != Some(0))),
        Some(_) => Err(bad_json(field)),
    }
}

impl ClientConfig {
    /// 按存储器把请求里的 Map 转成配置；未知字段忽略。
    pub(in crate::file) fn from_map(storage: Storage, map: &Map<String, Value>) -> Result<Self> {
        let mut config = Self {
            class: storage.class(),
            storage: Some(storage),
            ..Self::default()
        };
        let has = |names: &[Storage]| names.contains(&storage);
        use Storage::*;
        if has(&[S3]) {
            config.endpoint = string_field(map, "endpoint")?;
            config.bucket = string_field(map, "bucket")?;
            config.access_key = string_field(map, "accessKey")?;
            config.access_secret = string_field(map, "accessSecret")?;
            config.enable_path_style_access = bool_field(map, "enablePathStyleAccess")?;
            config.enable_public_access = bool_field(map, "enablePublicAccess")?;
            config.region = string_field(map, "region")?;
        }
        if has(&[Local, Ftp, Sftp]) {
            config.base_path = string_field(map, "basePath")?;
        }
        config.domain = string_field(map, "domain")?;
        if has(&[Ftp, Sftp]) {
            config.host = string_field(map, "host")?;
            config.port = int_field(map, "port")?;
            config.username = string_field(map, "username")?;
            config.password = string_field(map, "password")?;
        }
        if has(&[Ftp]) {
            config.mode = string_field(map, "mode")?;
        }
        Ok(config)
    }

    /// 读库里的 JSON。
    pub(in crate::file) fn parse(json: &str) -> Result<Self> {
        let value: Value = serde_json::from_str(json).map_err(Error::internal)?;
        let map = value
            .as_object()
            .ok_or_else(|| Error::internal("文件存储配置不是 JSON 对象"))?;
        let class = map
            .get("@class")
            .and_then(Value::as_str)
            .ok_or_else(|| Error::internal("缺少 FileClientConfig 类型"))?;
        let storage = Storage::of_class(class)
            .ok_or_else(|| Error::internal("未知的 FileClientConfig 类型"))?;
        Self::from_map(storage, map)
    }

    pub(in crate::file) fn to_json(&self) -> Result<String> {
        serde_json::to_string(self).map_err(Error::internal)
    }

    pub(in crate::file) fn to_value(&self) -> Value {
        serde_json::to_value(self).unwrap_or(Value::Null)
    }
}

impl Validate for ClientConfig {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        let domain = self.domain.as_deref();
        match self.storage {
            Some(Storage::Db) => {
                v.check("domain", not_empty(domain), "domain 不能为空")
                    .check("domain", url(domain), "domain 必须是 URL 格式");
            }
            Some(Storage::Local) => {
                v.check(
                    "basePath",
                    not_empty(self.base_path.as_deref()),
                    "基础路径不能为空",
                )
                .check("domain", not_empty(domain), "domain 不能为空")
                .check("domain", url(domain), "domain 必须是 URL 格式");
            }
            Some(storage @ (Storage::Ftp | Storage::Sftp)) => {
                v.check(
                    "basePath",
                    not_empty(self.base_path.as_deref()),
                    "基础路径不能为空",
                )
                .check("domain", not_empty(domain), "domain 不能为空")
                .check("domain", url(domain), "domain 必须是 URL 格式")
                .check("host", not_empty(self.host.as_deref()), "host 不能为空")
                .check("port", self.port.is_some(), "port 不能为空")
                .check(
                    "username",
                    not_empty(self.username.as_deref()),
                    "用户名不能为空",
                )
                .check(
                    "password",
                    not_empty(self.password.as_deref()),
                    "密码不能为空",
                );
                if storage == Storage::Ftp {
                    v.check("mode", not_empty(self.mode.as_deref()), "连接模式不能为空");
                }
            }
            Some(Storage::S3) => {
                let qiniu_without_domain = self
                    .endpoint
                    .as_deref()
                    .is_some_and(|endpoint| endpoint.contains("qiniucs.com"))
                    && domain.is_none_or(str::is_empty);
                v.check("endpoint", self.endpoint.is_some(), "endpoint 不能为空")
                    .check("domain", url(domain), "domain 必须是 URL 格式")
                    .check("bucket", self.bucket.is_some(), "bucket 不能为空")
                    .check("accessKey", self.access_key.is_some(), "accessKey 不能为空")
                    .check(
                        "accessSecret",
                        self.access_secret.is_some(),
                        "accessSecret 不能为空",
                    )
                    .check(
                        "enablePathStyleAccess",
                        self.enable_path_style_access.is_some(),
                        "enablePathStyleAccess 不能为空",
                    )
                    .check(
                        "enablePublicAccess",
                        self.enable_public_access.is_some(),
                        "是否公开访问不能为空",
                    )
                    .check("domainValid", !qiniu_without_domain, "domain 不能为空");
            }
            None => {}
        }
        v.finish()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn config_json() {
        let json = r#"{"@class":"cn.iocoder.yudao.module.infra.framework.file.core.client.local.LocalFileClientConfig","basePath":"/tmp/f","domain":"http://127.0.0.1:48080","extra":1}"#;
        let config = ClientConfig::parse(json).unwrap();
        assert_eq!(config.storage, Some(Storage::Local));
        assert_eq!(
            config.to_json().unwrap(),
            r#"{"@class":"cn.iocoder.yudao.module.infra.framework.file.core.client.local.LocalFileClientConfig","basePath":"/tmp/f","domain":"http://127.0.0.1:48080"}"#
        );
        // 老包名按类名识别
        let legacy =
            ClientConfig::parse(r#"{"@class":"x.y.DBFileClientConfig","domain":"http://a"}"#)
                .unwrap();
        assert_eq!(legacy.storage, Some(Storage::Db));
        let empty = ClientConfig::from_map(Storage::Db, &Map::new()).unwrap();
        assert!(empty.validate().is_err());
        let ftp = ClientConfig::from_map(
            Storage::Ftp,
            serde_json::json!({"port": "21"}).as_object().unwrap(),
        )
        .unwrap();
        assert_eq!(ftp.port, Some(21));
    }
}
