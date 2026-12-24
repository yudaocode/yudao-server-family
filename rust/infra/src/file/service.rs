//! 文件，对应 Java `FileServiceImpl`、`FileMapper`。`infra_file` 忽略租户。
//!
//! 元数据（`infra_file`）与存储内容的先后：
//! - 上传同 Java，不在事务里：先写存储内容，再登记元数据。登记失败时保留已写入的内容，DB 存储器也一样；
//! - 删除同 Java，不在事务里：先删存储内容，再标记删除记录（写 updater、update_time）。存储删除失败时
//!   记录保留。批量删除先逐个校验路径并删存储内容，最后一次删除全部记录：中途失败时，之前的内容已经
//!   删除，所有记录都保留；
//! - 同一 `(configId, path)` 有多条记录时（同日同名重复上传会覆盖同一对象），删除任意一条都会删掉存储
//!   内容，其余记录随之读不到内容。

use sea_orm::{
    ActiveValue::NotSet, ActiveValue::Set, ColumnTrait, ConnectionTrait, DatabaseConnection,
    EntityTrait, QueryFilter, QueryOrder,
};
use sha2::{Digest, Sha256};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted};
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::client::FileClients;
use super::dto::{FileCreateReqVo, FilePageQuery};
use super::file_config::{get_file_client, get_master_file_client};
use super::filetype::{self, Content};
use super::mime;
use super::path::{
    ext_name, file_name, remove_url_query, validate_directory, validate_file_name, validate_path,
};
use crate::entity::file::{ActiveModel, Column, Entity, Model};
use crate::enums::error_code::{FILE_IS_EMPTY, FILE_NOT_EXISTS, FILE_TYPE_NOT_ALLOWED};

fn alive() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

/// `validateFileType`：按文件名识别，必须在白名单。
fn validate_file_type(name: &str) -> Result<&'static str> {
    let mime = mime::detect_by_name(name);
    if !mime::is_allowed_file_type(mime, name) {
        return Err(Error::service(FILE_TYPE_NOT_ALLOWED));
    }
    Ok(mime)
}

fn validate_content_type(mime: &str, name: &str) -> Result<()> {
    let name_type = if ext_name(name).is_empty() {
        None
    } else {
        Some(validate_file_type(name)?)
    };
    if !mime::is_content_type_allowed(mime, name, name_type) {
        return Err(Error::service(FILE_TYPE_NOT_ALLOWED));
    }
    Ok(())
}

fn append_extension(name: String, mime: &str) -> String {
    if !ext_name(&name).is_empty() {
        return name;
    }
    name + filetype::extension(mime).unwrap_or_default()
}

/// `generateUploadPath`：`[directory/]yyyyMMdd/name`。
fn generate_upload_path(name: &str, directory: Option<&str>) -> Result<String> {
    validate_file_name(Some(name.to_owned()))?;
    validate_path(name)?;
    validate_directory(directory)?;
    let prefix = yudao_framework::common::util::time::now().format("%Y%m%d");
    let mut path = format!("{prefix}/{name}");
    if let Some(directory) = directory.filter(|directory| !directory.is_empty()) {
        path = format!("{directory}/{path}");
    }
    Ok(path)
}

/// 上传（模式一）：校验名称与实际内容类型，写主存储器，再记录 `infra_file`。
pub(super) async fn create_file(
    db: &DatabaseConnection,
    clients: &FileClients,
    operator: Option<String>,
    content: Vec<u8>,
    name: Option<String>,
    directory: Option<&str>,
) -> Result<String> {
    let name = validate_file_name(name)?;
    if content.is_empty() {
        return Err(Error::service(FILE_IS_EMPTY));
    }
    let name = match name.filter(|name| !name.is_empty()) {
        Some(name) => name,
        None => hex::encode(Sha256::digest(&content)),
    };
    let mime = Content::new(&content).detect(Some(&name));
    validate_content_type(mime, &name)?;
    let name = append_extension(name, mime);
    let path = generate_upload_path(&name, directory)?;
    let client = get_master_file_client(db, clients).await?;
    let size = content.len() as i32;
    // 登记失败时保留已写入的内容，返回原错误
    let url = client
        .upload(db, content, &path, mime, operator.clone())
        .await?;
    let now = yudao_framework::common::util::time::now();
    let model = ActiveModel {
        config_id: Set(Some(client.id)),
        name: Set(Some(name)),
        path: Set(path),
        url: Set(url.clone()),
        r#type: Set(Some(mime.to_owned())),
        size: Set(size),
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
    Ok(url)
}

/// 前端直传（模式二）之后记录文件：只校验名称与路径的类型。
pub(super) async fn create_file_record<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: FileCreateReqVo,
) -> Result<i64> {
    let path = req.path.unwrap_or_default();
    validate_path(&path)?;
    let name = validate_file_name(req.name)?.unwrap_or_default();
    let mime = validate_file_type(&name)?;
    if mime != validate_file_type(file_name(&path))? {
        return Err(Error::service(FILE_TYPE_NOT_ALLOWED));
    }
    // 移除签名参数等查询串；地址无法解析时按系统异常（见 `remove_url_query`）
    let url = remove_url_query(req.url.unwrap_or_default())?;
    let now = yudao_framework::common::util::time::now();
    let model = ActiveModel {
        config_id: Set(req.config_id),
        name: Set(Some(name)),
        path: Set(path),
        url: Set(url),
        r#type: Set(Some(mime.to_owned())),
        // Java 允许 size 为 null，交给数据库约束报错
        size: match req.size {
            Some(size) => Set(i32::try_from(size).map_err(Error::internal)?),
            None => NotSet,
        },
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    Ok(yudao_framework::db::insert(db, model)
        .await?
        .exec_with_returning(db)
        .await?
        .id)
}

/// `presignPutUrl`：先生成路径、校验类型，再由主存储器签名 PUT 与 GET；只有 S3 支持，
/// 其它存储器为 500「系统异常」。返回 `(configId, uploadUrl, url, path)`。
pub(super) async fn presign_put_url<C: ConnectionTrait>(
    db: &C,
    clients: &FileClients,
    name: &str,
    directory: Option<&str>,
) -> Result<(i64, String, String, String)> {
    let path = generate_upload_path(name, directory)?;
    validate_file_type(name)?;
    let client = get_master_file_client(db, clients).await?;
    let upload_url = client.presign_put_url(&path)?;
    let url = client.presign_get_url(&path)?;
    Ok((client.id, upload_url, url, path))
}

pub(super) async fn get_file<C: ConnectionTrait>(db: &C, id: i64) -> Result<Model> {
    alive()
        .filter(Column::Id.eq(id))
        .one(db)
        .await?
        .ok_or_else(|| Error::service(FILE_NOT_EXISTS))
}

/// 校验路径后从存储器删除文件内容，不管是否还有其它记录指向同一对象。
async fn delete_content(
    db: &DatabaseConnection,
    clients: &FileClients,
    file: &Model,
) -> Result<()> {
    validate_path(&file.path)?;
    let client = get_file_client(db, clients, file.config_id).await?;
    client.delete(db, &file.path).await
}

pub(super) async fn delete_file(
    db: &DatabaseConnection,
    clients: &FileClients,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    let file = get_file(db, id).await?;
    delete_content(db, clients, &file).await?;
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.eq(id))
        .exec(db)
        .await?;
    Ok(())
}

/// 批量删除：逐个删除存储内容，遇到错误即返回；全部成功后一次删除记录。不存在的忽略。
pub(super) async fn delete_file_list(
    db: &DatabaseConnection,
    clients: &FileClients,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    // Java `selectByIds` 没有排序，按主键查询时即编号升序
    let files = alive()
        .filter(Column::Id.is_in(ids.iter().copied()))
        .order_by_asc(Column::Id)
        .all(db)
        .await?;
    for file in &files {
        delete_content(db, clients, file).await?;
    }
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_file_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: FilePageQuery,
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(path) = query.path.filter(|value| has_text(value)) {
        select = select.filter(Column::Path.contains(path));
    }
    if let Some(kind) = query.r#type.filter(|value| has_text(value)) {
        select = select.filter(Column::Type.contains(kind));
    }
    select = match query.create_time {
        [Some(begin), Some(end)] => select.filter(Column::CreateTime.between(begin, end)),
        [Some(begin), None] => select.filter(Column::CreateTime.gte(begin)),
        [None, Some(end)] => select.filter(Column::CreateTime.lte(end)),
        [None, None] => select,
    };
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// 下载：返回 `(文件名, 内容)`；内容不存在为 `None`。
pub(super) async fn get_file_content<C: ConnectionTrait>(
    db: &C,
    clients: &FileClients,
    config_id: i64,
    path: &str,
) -> Result<Option<(String, Vec<u8>)>> {
    validate_path(path)?;
    let client = get_file_client(db, clients, Some(config_id)).await?;
    let Some(content) = client.get_content(db, path).await? else {
        return Ok(None);
    };
    // `selectLatestByConfigIdAndPath`：同路径取 id 最大的记录
    let record = alive()
        .filter(Column::ConfigId.eq(config_id))
        .filter(Column::Path.eq(path))
        .order_by_desc(Column::Id)
        .one(db)
        .await?;
    let filename = record
        .and_then(|record| record.name)
        .filter(|name| !name.is_empty())
        .unwrap_or_else(|| file_name(path).to_owned());
    Ok(Some((filename, content)))
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;

    use super::super::filetype::tests::{case_files, rows};
    use super::*;

    /// 377 份语料各配 59 个文件名，逐条比对 Java 的上传与下载：
    /// 类型、是否放行、补扩展名后的文件名，以及下载的 `Content-Type`、打开方式与沙箱。
    #[test]
    fn upload_and_download_match_java() {
        let files = case_files();
        let rows = rows(&files, "upload_probe.tsv");
        assert_eq!(rows.len(), 377 * 59);
        let mut contents = HashMap::new();
        let mut failures = Vec::new();
        for row in &rows {
            let content = contents
                .entry(row[0])
                .or_insert_with(|| Content::new(&files[&format!("corpus/{}", row[0])]));
            let name = row[1];
            let mime = content.detect(Some(name));
            let upload = if validate_content_type(mime, name).is_ok() {
                format!("{mime} OK {}", append_extension(name.to_owned(), mime))
            } else {
                format!("{mime} NOT_ALLOWED")
            };
            let (mime, disposition, sandbox) = mime::attachment_headers(content, name);
            let kind = disposition.split(';').next().unwrap_or_default();
            let sandbox = if sandbox { " sandbox" } else { "" };
            let download = format!("{mime} {kind}{sandbox}");
            if (upload.as_str(), download.as_str()) != (row[2], row[3]) {
                failures.push(format!("{row:?}：{upload}，{download}"));
            }
        }
        let shown = failures[..failures.len().min(30)].join("\n");
        assert!(
            failures.is_empty(),
            "{} 条不一致：\n{shown}",
            failures.len()
        );
    }

    #[test]
    fn upload_path() {
        let date = yudao_framework::common::util::time::now()
            .format("%Y%m%d")
            .to_string();
        assert_eq!(
            generate_upload_path("a.png", None).unwrap(),
            format!("{date}/a.png")
        );
        assert_eq!(
            generate_upload_path("a.png", Some("x/y")).unwrap(),
            format!("x/y/{date}/a.png")
        );
        assert!(generate_upload_path("a.png", Some("../y")).is_err());
        assert_eq!(append_extension("abc".into(), "image/png"), "abc.png");
        assert_eq!(append_extension("abc.txt".into(), "image/png"), "abc.txt");
    }
}
