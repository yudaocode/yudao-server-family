//! 文件存储器配置与客户端，对应 Java `FileClientConfig` 子类、`FileStorageEnum`、`FileClient` 各实现；
//! LOCAL、FTP、SFTP、S3 的具体协议在同级 `local`、`ftp`、`sftp`、`s3` 模块。
//!
//! 配置以 JSON 存在 `infra_file_config.config`，`@class` 为 Java 完整类名（兼容老包名：按最后一段类名识别）。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use serde::Serialize;
use serde_json::{Map, Value};
use validator::{Validate, ValidationErrors};
use yudao_framework::common::validation::{Violations, not_empty, url};
use yudao_framework::db::{mark_deleted, not_deleted};
use yudao_framework::{Error, Result};

use super::ftp::FtpClient;
use super::local::LocalStore;
use super::path::encode_url_path;
use super::s3::S3Client;
use super::sftp::SftpClient;
use crate::entity::file_content;

const CLASS_PREFIX: &str = "cn.iocoder.yudao.module.infra.framework.file.core.client";

/// `FileStorageEnum`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Storage {
    Db,
    Local,
    Ftp,
    Sftp,
    S3,
}

impl Storage {
    pub(super) fn of(storage: i32) -> Option<Self> {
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
pub(super) struct ClientConfig {
    #[serde(rename = "@class")]
    class: String,
    #[serde(skip)]
    pub(super) storage: Option<Storage>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) endpoint: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) base_path: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) domain: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) host: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) port: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) username: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) password: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) mode: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) bucket: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) access_key: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) access_secret: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) enable_path_style_access: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) enable_public_access: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(super) region: Option<String>,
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
    pub(super) fn from_map(storage: Storage, map: &Map<String, Value>) -> Result<Self> {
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
    pub(super) fn parse(json: &str) -> Result<Self> {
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

    pub(super) fn to_json(&self) -> Result<String> {
        serde_json::to_string(self).map_err(Error::internal)
    }

    pub(super) fn to_value(&self) -> Value {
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

/// 一个存储器实例（Java `FileClient`），每次按配置现建，不缓存。
pub(super) struct FileClient {
    pub id: i64,
    config: ClientConfig,
}

/// Java `UnsupportedOperationException("不支持的操作")`，兜底为 500「系统异常」。
fn unsupported() -> Error {
    Error::internal("不支持的操作")
}

fn unknown_storage() -> Error {
    Error::internal("未知的文件存储器")
}

impl FileClient {
    pub(super) fn new(id: i64, config: ClientConfig) -> Self {
        Self { id, config }
    }

    /// DB 存储器的内容与元数据在同一个数据库里，可以放进同一事务；其它都是外置存储。
    pub(super) fn is_db(&self) -> bool {
        self.config.storage == Some(Storage::Db)
    }

    /// `AbstractFileClient.formatFileUrl`。
    fn format_file_url(&self, path: &str) -> String {
        let domain = self.config.domain.as_deref().unwrap_or("null");
        format!(
            "{domain}/admin-api/infra/file/{}/get/{}",
            self.id,
            encode_url_path(path)
        )
    }

    fn local(&self) -> Result<LocalStore> {
        LocalStore::new(self.config.base_path.as_deref().unwrap_or_default())
    }

    /// 上传，返回访问 URL。`mime` 只有 S3 使用（Content-Type）。
    pub(super) async fn upload<C: ConnectionTrait>(
        &self,
        db: &C,
        content: Vec<u8>,
        path: &str,
        mime: &str,
        operator: Option<String>,
    ) -> Result<String> {
        match self.config.storage {
            Some(Storage::Db) => {
                let now = yudao_framework::common::util::time::now();
                let model = file_content::ActiveModel {
                    config_id: Set(self.id),
                    path: Set(path.to_owned()),
                    content: Set(content),
                    creator: Set(operator.clone()),
                    updater: Set(operator),
                    create_time: Set(now),
                    update_time: Set(now),
                    ..Default::default()
                };
                yudao_framework::db::insert(db, model)
                    .await?
                    .exec(db)
                    .await?;
            }
            Some(Storage::Local) => self.local()?.write(path, &content).await?,
            Some(Storage::Ftp) => FtpClient::new(&self.config)?.upload(path, &content).await?,
            Some(Storage::Sftp) => {
                SftpClient::new(&self.config)?
                    .upload(path, &content)
                    .await?
            }
            Some(Storage::S3) => {
                return S3Client::new(&self.config)?
                    .upload(content, path, mime)
                    .await;
            }
            None => return Err(unknown_storage()),
        }
        Ok(self.format_file_url(path))
    }

    /// 删除；各存储器对“已不存在”都视为成功，便于部分失败后重试。
    pub(super) async fn delete<C: ConnectionTrait>(&self, db: &C, path: &str) -> Result<()> {
        match self.config.storage {
            Some(Storage::Db) => {
                use file_content::Column;
                mark_deleted(file_content::Entity::update_many())
                    .col_expr(
                        Column::UpdateTime,
                        Expr::value(yudao_framework::common::util::time::now()),
                    )
                    .filter(Column::ConfigId.eq(self.id))
                    .filter(Column::Path.eq(path))
                    .exec(db)
                    .await?;
                Ok(())
            }
            Some(Storage::Local) => self.local()?.delete(path).await,
            Some(Storage::Ftp) => FtpClient::new(&self.config)?.delete(path).await,
            Some(Storage::Sftp) => SftpClient::new(&self.config)?.delete(path).await,
            Some(Storage::S3) => S3Client::new(&self.config)?.delete(path).await,
            None => Err(unknown_storage()),
        }
    }

    /// 读文件内容；不存在时为 `None`（SFTP、S3 与 Java 一样直接报错）。
    /// DB 存储取同路径最后上传的一条。
    pub(super) async fn get_content<C: ConnectionTrait>(
        &self,
        db: &C,
        path: &str,
    ) -> Result<Option<Vec<u8>>> {
        match self.config.storage {
            Some(Storage::Db) => {
                use file_content::Column;
                let latest = file_content::Entity::find()
                    .filter(Column::ConfigId.eq(self.id))
                    .filter(Column::Path.eq(path))
                    .filter(not_deleted(file_content::Entity))
                    .order_by_desc(Column::Id)
                    .one(db)
                    .await?;
                Ok(latest.map(|model| model.content))
            }
            Some(Storage::Local) => self.local()?.read(path).await,
            Some(Storage::Ftp) => FtpClient::new(&self.config)?.get_content(path).await,
            Some(Storage::Sftp) => SftpClient::new(&self.config)?
                .get_content(path)
                .await
                .map(Some),
            Some(Storage::S3) => S3Client::new(&self.config)?
                .get_content(path)
                .await
                .map(Some),
            None => Err(unknown_storage()),
        }
    }

    /// `presignPutUrl`：只有 S3 支持。
    pub(super) fn presign_put_url(&self, path: &str) -> Result<String> {
        match self.config.storage {
            Some(Storage::S3) => Ok(S3Client::new(&self.config)?.presign_put_url(path)),
            _ => Err(unsupported()),
        }
    }

    /// `presignGetUrl(url, null)`：只有 S3 支持。
    pub(super) fn presign_get_url(&self, url: &str) -> Result<String> {
        match self.config.storage {
            Some(Storage::S3) => Ok(S3Client::new(&self.config)?.presign_get_url(url)),
            _ => Err(unsupported()),
        }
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

    #[test]
    fn file_url_and_debug() {
        let mut config = ClientConfig::from_map(Storage::Local, &Map::new()).unwrap();
        config.base_path = Some("/tmp/base".into());
        config.domain = Some("http://d".into());
        let client = FileClient::new(9, config);
        assert_eq!(
            client.format_file_url("a/中.png"),
            "http://d/admin-api/infra/file/9/get/a/%E4%B8%AD.png"
        );
        let sftp = ClientConfig::from_map(
            Storage::Sftp,
            serde_json::json!({"password": "pw-secret"})
                .as_object()
                .unwrap(),
        )
        .unwrap();
        let s3 = ClientConfig::from_map(
            Storage::S3,
            serde_json::json!({"accessSecret": "sk-secret"})
                .as_object()
                .unwrap(),
        )
        .unwrap();
        let text = format!("{sftp:?} {s3:?}");
        assert!(
            !text.contains("pw-secret") && !text.contains("sk-secret"),
            "{text}"
        );
        assert!(text.contains("***"), "{text}");
    }
}
