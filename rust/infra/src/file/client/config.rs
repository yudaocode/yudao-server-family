//! 文件存储器配置，对应 Java `FileClientConfig` 各子类与 `FileStorageEnum`。
//!
//! 配置以 JSON 存在 `infra_file_config.config`，`@class` 为 Java 完整类名（兼容老包名：按最后一段类名识别）。

use super::convert;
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
        // Java `StrUtil.subAfter(type, ".", true)`：没有 `.` 时取不到类名
        match class.rsplit_once('.')?.1 {
            "DBFileClientConfig" => Some(Self::Db),
            "LocalFileClientConfig" => Some(Self::Local),
            "FtpFileClientConfig" => Some(Self::Ftp),
            "SftpFileClientConfig" => Some(Self::Sftp),
            "S3FileClientConfig" => Some(Self::S3),
            _ => None,
        }
    }
}

/// 存储配置。JSON 输出见 `to_json`：`@class` 在前，字段按 Java 声明顺序，null 照常输出。
/// `Debug` 手写，密码与密钥不进日志。
#[derive(Clone, Default)]
pub(in crate::file) struct ClientConfig {
    class: String,
    pub(in crate::file) storage: Option<Storage>,
    pub(in crate::file) endpoint: Option<String>,
    pub(in crate::file) base_path: Option<String>,
    pub(in crate::file) domain: Option<String>,
    pub(in crate::file) host: Option<String>,
    pub(in crate::file) port: Option<i64>,
    pub(in crate::file) username: Option<String>,
    pub(in crate::file) password: Option<String>,
    pub(in crate::file) mode: Option<String>,
    pub(in crate::file) bucket: Option<String>,
    pub(in crate::file) access_key: Option<String>,
    pub(in crate::file) access_secret: Option<String>,
    pub(in crate::file) enable_path_style_access: Option<bool>,
    pub(in crate::file) enable_public_access: Option<bool>,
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

/// hutool `Convert` 的字段转换（见 `convert.rs`）。
fn string_field(map: &Map<String, Value>, field: &str) -> Result<Option<String>> {
    map.get(field).map_or(Ok(None), convert::to_string)
}

fn int_field(map: &Map<String, Value>, field: &str) -> Result<Option<i64>> {
    Ok(map
        .get(field)
        .map_or(Ok(None), convert::to_int)?
        .map(i64::from))
}

fn bool_field(map: &Map<String, Value>, field: &str) -> Result<Option<bool>> {
    Ok(map.get(field).and_then(convert::to_bool))
}

fn text(value: &Option<String>) -> Value {
    value.clone().map_or(Value::Null, Value::String)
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

    /// 读库里的 `config` 列：空白（`Character.isWhitespace`）读成 `None`，其余按 `parse`。
    pub(in crate::file) fn read_stored(json: &str) -> Result<Option<Self>> {
        if convert::is_blank(json) {
            return Ok(None);
        }
        Self::parse(json).map(Some)
    }

    /// 按 Java 声明顺序的字段（Jackson 输出顺序）。
    fn entries(&self) -> Vec<(&'static str, Value)> {
        let int = |value: Option<i64>| value.map_or(Value::Null, Value::from);
        let flag = |value: Option<bool>| value.map_or(Value::Null, Value::Bool);
        match self.storage {
            Some(Storage::Db) => vec![("domain", text(&self.domain))],
            Some(Storage::Local) => vec![
                ("basePath", text(&self.base_path)),
                ("domain", text(&self.domain)),
            ],
            Some(storage @ (Storage::Ftp | Storage::Sftp)) => {
                let mut entries = vec![
                    ("basePath", text(&self.base_path)),
                    ("domain", text(&self.domain)),
                    ("host", text(&self.host)),
                    ("port", int(self.port)),
                    ("username", text(&self.username)),
                    ("password", text(&self.password)),
                ];
                if storage == Storage::Ftp {
                    entries.push(("mode", text(&self.mode)));
                }
                entries
            }
            Some(Storage::S3) => vec![
                ("endpoint", text(&self.endpoint)),
                ("domain", text(&self.domain)),
                ("bucket", text(&self.bucket)),
                ("accessKey", text(&self.access_key)),
                ("accessSecret", text(&self.access_secret)),
                ("enablePathStyleAccess", flag(self.enable_path_style_access)),
                ("enablePublicAccess", flag(self.enable_public_access)),
                ("region", text(&self.region)),
            ],
            None => Vec::new(),
        }
    }

    /// `@class` 在前，其余字段按声明顺序，null 照常输出（Spring 的 ObjectMapper 不省略 null）。
    pub(in crate::file) fn to_json(&self) -> Result<String> {
        let mut out = String::from("{\"@class\":");
        out.push_str(&serde_json::to_string(&self.class).map_err(Error::internal)?);
        for (name, value) in self.entries() {
            out.push(',');
            out.push_str(&serde_json::to_string(name).map_err(Error::internal)?);
            out.push(':');
            out.push_str(&serde_json::to_string(&value).map_err(Error::internal)?);
        }
        out.push('}');
        Ok(out)
    }

    pub(in crate::file) fn to_value(&self) -> Value {
        self.to_json()
            .ok()
            .and_then(|json| serde_json::from_str(&json).ok())
            .unwrap_or(Value::Null)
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
