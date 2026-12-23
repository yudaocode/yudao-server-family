//! 文件存储器客户端，对应 Java `FileClient` 各实现：DB 存储在这里实现，LOCAL、FTP、SFTP、S3 的具体协议在同级
//! `local`、`ftp`、`sftp`、`s3`。

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::db::{mark_deleted, not_deleted};
use yudao_framework::{Error, Result};

use super::config::{ClientConfig, Storage};
use super::ftp::FtpClient;
use super::local::LocalStore;
use super::s3::S3Client;
use super::sftp::SftpClient;
use crate::entity::file_content;
use crate::file::path::encode_url_path;

/// 一个存储器实例（Java `FileClient`）。存储器类型在创建时确定，之后只换配置；连接每次操作新建。
#[derive(Clone)]
pub(in crate::file) struct FileClient {
    pub id: i64,
    storage: Storage,
    config: ClientConfig,
}

/// 本进程建过的客户端（Java `FileClientFactoryImpl`），按配置编号保存，配置删除后仍保留。
#[derive(Clone, Default)]
pub(crate) struct FileClients(Arc<Mutex<HashMap<i64, FileClient>>>);

impl FileClients {
    /// `getFileClient`：没有建过时为 `None`。
    pub(in crate::file) fn get(&self, id: i64) -> Option<FileClient> {
        self.lock().get(&id).cloned()
    }

    /// `createOrUpdateFileClient`：没有建过时按 `storage` 创建，配置类不一致则创建失败；建过的只换配置，存储器
    /// 类型不变。
    pub(in crate::file) fn create_or_update(
        &self,
        id: i64,
        storage: i32,
        config: ClientConfig,
    ) -> Result<FileClient> {
        let mut clients = self.lock();
        let client = match clients.entry(id) {
            Entry::Occupied(entry) => {
                let client = entry.into_mut();
                client.config = config;
                client
            }
            Entry::Vacant(entry) => {
                let storage = Storage::of(storage)
                    .filter(|storage| config.storage == Some(*storage))
                    .ok_or_else(|| Error::internal("文件配置的 config 与存储器不一致"))?;
                entry.insert(FileClient::new(id, storage, config))
            }
        };
        Ok(client.clone())
    }

    fn lock(&self) -> MutexGuard<'_, HashMap<i64, FileClient>> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// Java `UnsupportedOperationException("不支持的操作")`，兜底为 500「系统异常」。
fn unsupported() -> Error {
    Error::internal("不支持的操作")
}

impl FileClient {
    fn new(id: i64, storage: Storage, config: ClientConfig) -> Self {
        Self {
            id,
            storage,
            config,
        }
    }

    /// 客户端的配置。改过 `storage` 又换了配置时，配置类与客户端不一致，Java 取配置时类型转换失败（系统
    /// 异常）；DB 存储器的读取、删除不取配置，不受影响。
    fn config(&self) -> Result<&ClientConfig> {
        if self.config.storage != Some(self.storage) {
            return Err(Error::internal("文件配置的 config 与客户端不一致"));
        }
        Ok(&self.config)
    }

    /// `AbstractFileClient.formatFileUrl`。
    fn format_file_url(&self, path: &str) -> Result<String> {
        let domain = self.config()?.domain.as_deref().unwrap_or("null");
        Ok(format!(
            "{domain}/admin-api/infra/file/{}/get/{}",
            self.id,
            encode_url_path(path)
        ))
    }

    fn local(&self) -> Result<LocalStore> {
        LocalStore::new(self.config()?.base_path.as_deref().unwrap_or_default())
    }

    /// 上传，返回访问 URL。`mime` 只有 S3 使用（Content-Type）。
    pub(in crate::file) async fn upload<C: ConnectionTrait>(
        &self,
        db: &C,
        content: Vec<u8>,
        path: &str,
        mime: &str,
        operator: Option<String>,
    ) -> Result<String> {
        match self.storage {
            Storage::Db => {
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
            Storage::Local => self.local()?.write(path, &content).await?,
            Storage::Ftp => {
                FtpClient::new(self.config()?)?
                    .upload(path, &content)
                    .await?
            }
            Storage::Sftp => {
                SftpClient::new(self.config()?)?
                    .upload(path, &content)
                    .await?
            }
            Storage::S3 => {
                return S3Client::new(self.config()?)?
                    .upload(content, path, mime)
                    .await;
            }
        }
        self.format_file_url(path)
    }

    /// 删除；文件不存在时 SFTP 与 Java 一样报错，其它存储器视为成功（FTP 所在目录也不存在时报错）。
    pub(in crate::file) async fn delete<C: ConnectionTrait>(
        &self,
        db: &C,
        path: &str,
    ) -> Result<()> {
        match self.storage {
            Storage::Db => {
                use file_content::Column;
                // `deleteByConfigIdAndPath` 是 `delete(wrapper)`，没有更新填充
                mark_deleted(file_content::Entity::update_many())
                    .filter(Column::ConfigId.eq(self.id))
                    .filter(Column::Path.eq(path))
                    .exec(db)
                    .await?;
                Ok(())
            }
            Storage::Local => self.local()?.delete(path).await,
            Storage::Ftp => FtpClient::new(self.config()?)?.delete(path).await,
            Storage::Sftp => SftpClient::new(self.config()?)?.delete(path).await,
            Storage::S3 => S3Client::new(self.config()?)?.delete(path).await,
        }
    }

    /// 读文件内容；不存在时为 `None`（SFTP、S3 与 Java 一样直接报错）。
    /// DB 存储取同路径最后上传的一条。
    pub(in crate::file) async fn get_content<C: ConnectionTrait>(
        &self,
        db: &C,
        path: &str,
    ) -> Result<Option<Vec<u8>>> {
        match self.storage {
            Storage::Db => {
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
            Storage::Local => self.local()?.read(path).await,
            Storage::Ftp => FtpClient::new(self.config()?)?.get_content(path).await,
            Storage::Sftp => SftpClient::new(self.config()?)?
                .get_content(path)
                .await
                .map(Some),
            Storage::S3 => S3Client::new(self.config()?)?
                .get_content(path)
                .await
                .map(Some),
        }
    }

    /// `presignPutUrl`：只有 S3 支持。
    pub(in crate::file) fn presign_put_url(&self, path: &str) -> Result<String> {
        match self.storage {
            Storage::S3 => Ok(S3Client::new(self.config()?)?.presign_put_url(path)),
            _ => Err(unsupported()),
        }
    }

    /// `presignGetUrl(url, null)`：只有 S3 支持。
    pub(in crate::file) fn presign_get_url(&self, url: &str) -> Result<String> {
        match self.storage {
            Storage::S3 => S3Client::new(self.config()?)?.presign_get_url(url),
            _ => Err(unsupported()),
        }
    }
}

#[cfg(test)]
mod tests {
    use serde_json::Map;

    use super::*;

    #[test]
    fn file_url_and_debug() {
        let mut config = ClientConfig::from_map(Storage::Local, &Map::new()).unwrap();
        config.base_path = Some("/tmp/base".into());
        config.domain = Some("http://d".into());
        let client = FileClient::new(9, Storage::Local, config);
        assert_eq!(
            client.format_file_url("a/中.png").unwrap(),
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

    #[test]
    fn clients_keep_storage_and_last_config() {
        let config = |storage: Storage, domain: &str| {
            let map = serde_json::json!({"domain": domain});
            ClientConfig::from_map(storage, map.as_object().unwrap()).unwrap()
        };
        let clients = FileClients::default();
        // 没有建过：配置类与 storage 不一致时创建失败，不留下客户端
        assert!(
            clients
                .create_or_update(1, 10, config(Storage::Db, "a"))
                .is_err()
        );
        assert!(clients.get(1).is_none());
        clients
            .create_or_update(1, 1, config(Storage::Db, "a"))
            .unwrap();
        // 建过之后只改 storage：类型不变，配置取最新
        let client = clients
            .create_or_update(1, 10, config(Storage::Db, "b"))
            .unwrap();
        assert!(client.storage == Storage::Db);
        assert!(client.format_file_url("x").unwrap().starts_with("b/"));
        // 又换成别的存储器的配置：需要配置的操作报错
        clients
            .create_or_update(1, 10, config(Storage::Local, "c"))
            .unwrap();
        let client = clients.clone().get(1).unwrap();
        assert!(client.storage == Storage::Db && client.format_file_url("x").is_err());
    }
}
