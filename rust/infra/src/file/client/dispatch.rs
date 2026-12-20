//! 文件存储器客户端，对应 Java `FileClient` 各实现：DB 存储在这里实现，LOCAL、FTP、SFTP、S3 的具体协议在同级
//! `local`、`ftp`、`sftp`、`s3`。

use sea_orm::sea_query::Expr;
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

/// 一个存储器实例（Java `FileClient`），每次按配置现建，不缓存。
pub(in crate::file) struct FileClient {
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
    pub(in crate::file) fn new(id: i64, config: ClientConfig) -> Self {
        Self { id, config }
    }

    /// DB 存储器的内容与元数据在同一个数据库里，可以放进同一事务；其它都是外置存储。
    pub(in crate::file) fn is_db(&self) -> bool {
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
    pub(in crate::file) async fn upload<C: ConnectionTrait>(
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
    pub(in crate::file) async fn delete<C: ConnectionTrait>(
        &self,
        db: &C,
        path: &str,
    ) -> Result<()> {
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
    pub(in crate::file) async fn get_content<C: ConnectionTrait>(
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
    pub(in crate::file) fn presign_put_url(&self, path: &str) -> Result<String> {
        match self.config.storage {
            Some(Storage::S3) => Ok(S3Client::new(&self.config)?.presign_put_url(path)),
            _ => Err(unsupported()),
        }
    }

    /// `presignGetUrl(url, null)`：只有 S3 支持。
    pub(in crate::file) fn presign_get_url(&self, url: &str) -> Result<String> {
        match self.config.storage {
            Some(Storage::S3) => Ok(S3Client::new(&self.config)?.presign_get_url(url)),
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
