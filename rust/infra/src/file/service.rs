//! 文件，对应 Java `FileServiceImpl`、`FileMapper`。`infra_file` 忽略租户。
//!
//! 元数据（`infra_file`）与存储内容的一致性（Java 两步都不在事务里）：
//! - DB 存储器：`infra_file_content` 与 `infra_file` 的写入、删除放在同一个数据库事务；
//! - 外置存储（LOCAL、FTP、SFTP、S3）上传：先写存储再登记元数据；登记失败保留对象，避免误删并发上传。
//! - 删除：每个文件一个事务，锁住该记录（主键 `FOR UPDATE`）→ 标记删除（写 updater、update_time）→
//!   若没有其它在用记录引用同一对象再删存储 → 提交。存储删除失败则回滚，记录保持可见；存储已删但
//!   提交失败时记录仍在，SFTP 删除缺失文件会报错，需核对存储和记录后处理。批量删除先校验全部
//!   记录的路径与存储器配置，不通过时什么都不删；通过后逐个提交，中途存储失败时之前的已删除、之后的
//!   未处理；
//! - DB 存储的并发：上传事务先对 `infra_file_config` 配置行加共享锁，删除事务加排他锁。同一配置下
//!   的删除等进行中的上传提交后才检查引用（见 `delete_one`），删除期间新的上传等待，所以同路径
//!   “上传新记录”与“删除旧记录”不会把新内容一起标记删除；上传之间互不阻塞；
//! - 外部故障边界：外置存储不在事务里持锁做网络读写，并发的“同路径上传”与“删除旧记录”可能删掉
//!   刚覆盖写入的对象（Java 同样存在）；两个共享同一对象的记录被并发删除时可能都跳过存储删除，
//!   留下孤儿对象（不丢数据）。

use sea_orm::{
    ActiveValue::NotSet, ActiveValue::Set, ColumnTrait, ConnectionTrait, DatabaseConnection,
    EntityTrait, QueryFilter, QueryOrder, QuerySelect, TransactionTrait,
};
use sha2::{Digest, Sha256};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::{mark_deleted_by, not_deleted};
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::dto::{FileCreateReqVo, FilePageQuery};
use super::file_config::{get_file_client, get_master_file_client, lock_config};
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
fn validate_file_type(name: &str) -> Result<String> {
    let mime = mime::detect_by_name(Some(name));
    if !mime::is_allowed_file_type(&mime, name) {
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
    if !mime::is_content_type_allowed(mime, name, name_type.as_deref()) {
        return Err(Error::service(FILE_TYPE_NOT_ALLOWED));
    }
    Ok(())
}

fn append_extension(name: String, mime: &str) -> String {
    if !ext_name(&name).is_empty() {
        return name;
    }
    match mime::extension(mime) {
        Some(ext) => name + &ext,
        None => name,
    }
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
    let mime = mime::detect(&content, Some(&name));
    validate_content_type(&mime, &name)?;
    let name = append_extension(name, &mime);
    let path = generate_upload_path(&name, directory)?;
    let client = get_master_file_client(db).await?;
    let size = content.len() as i32;
    let now = yudao_framework::common::util::time::now();
    let record = |url: String| ActiveModel {
        config_id: Set(Some(client.id)),
        name: Set(Some(name.clone())),
        path: Set(path.clone()),
        url: Set(url),
        r#type: Set(Some(mime.clone())),
        size: Set(size),
        creator: Set(operator.clone()),
        updater: Set(operator.clone()),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    if client.is_db() {
        let txn = db.begin().await?;
        lock_config(&txn, client.id, false).await?;
        let url = client
            .upload(&txn, content, &path, &mime, operator.clone())
            .await?;
        yudao_framework::db::insert(&txn, record(url.clone()))
            .await?
            .exec(&txn)
            .await?;
        txn.commit().await?;
        return Ok(url);
    }
    // 外部对象可能与其他实例的上传共享，登记失败时按 Java 保留对象并返回原错误。
    let url = client
        .upload(db, content, &path, &mime, operator.clone())
        .await?;
    yudao_framework::db::insert(db, record(url.clone()))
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
        r#type: Set(Some(mime)),
        // Java 允许 size 为 null，交给数据库约束报错
        size: req.size.map_or(NotSet, |size| Set(size as i32)),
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
    name: &str,
    directory: Option<&str>,
) -> Result<(i64, String, String, String)> {
    let path = generate_upload_path(name, directory)?;
    validate_file_type(name)?;
    let client = get_master_file_client(db).await?;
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

/// 删除一个文件（单独事务）：记录不存在返回 `None`。
///
/// DB 存储先取配置行排他锁，再锁文件行：此时同配置的上传要么已提交，要么在等锁。引用检查是
/// 事务内第一次一致性读（配置编号与客户端在事务外读取），MySQL 可重复读的快照在拿到锁之后建立，
/// 能看到全部已提交的上传；PostgreSQL 默认读已提交，每条语句都读最新数据。引用检查不加扫描锁
/// （`infra_file` 只有主键索引），不同配置的删除不会互等。
async fn delete_one(
    db: &DatabaseConnection,
    operator: Option<String>,
    id: i64,
) -> Result<Option<()>> {
    // 文件的 configId 与 path 不会变，先读出来：先校验路径（Java `validatePath` 在取客户端之前），再决定存储器与加锁
    let Some((config_id, path)) = alive()
        .select_only()
        .column(Column::ConfigId)
        .column(Column::Path)
        .filter(Column::Id.eq(id))
        .into_tuple::<(Option<i64>, String)>()
        .one(db)
        .await?
    else {
        return Ok(None);
    };
    validate_path(&path)?;
    let client = get_file_client(db, config_id).await?;
    let txn = db.begin().await?;
    if client.is_db() {
        // 等进行中的同配置上传提交，并挡住新的上传，直到本事务结束
        lock_config(&txn, client.id, true).await?;
    }
    let Some(file) = alive()
        .filter(Column::Id.eq(id))
        .lock_exclusive()
        .one(&txn)
        .await?
    else {
        return Ok(None);
    };
    // `fileMapper.deleteById` 带更新填充：写 updater（登录用户编号）与 update_time
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.eq(id))
        .exec(&txn)
        .await?;
    let shared = alive()
        .filter(Column::ConfigId.eq(client.id))
        .filter(Column::Path.eq(file.path.as_str()))
        .filter(Column::Id.ne(id))
        .one(&txn)
        .await?;
    if shared.is_none() {
        client.delete(&txn, &file.path).await?;
    }
    txn.commit().await?;
    Ok(Some(()))
}

pub(super) async fn delete_file(
    db: &DatabaseConnection,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    delete_one(db, operator, id)
        .await?
        .ok_or_else(|| Error::service(FILE_NOT_EXISTS))
}

/// 批量删除：先按 id 升序校验全部记录的路径与存储器配置，任何一条不通过就什么都不删（家族收紧，
/// Java 逐个删到出错为止）；通过后逐个提交，不存在的忽略。
pub(super) async fn delete_file_list(
    db: &DatabaseConnection,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    let mut ids = ids.to_vec();
    ids.sort_unstable();
    ids.dedup();
    if ids.is_empty() {
        return Ok(());
    }
    let files = alive()
        .select_only()
        .column(Column::ConfigId)
        .column(Column::Path)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .order_by_asc(Column::Id)
        .into_tuple::<(Option<i64>, String)>()
        .all(db)
        .await?;
    for (config_id, path) in files {
        validate_path(&path)?;
        get_file_client(db, config_id).await?;
    }
    for id in ids {
        delete_one(db, operator.clone(), id).await?;
    }
    Ok(())
}

pub(super) async fn get_file_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: FilePageQuery,
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(path) = query.path.filter(|value| !value.is_empty()) {
        select = select.filter(Column::Path.contains(path));
    }
    if let Some(kind) = query.r#type.filter(|value| !value.is_empty()) {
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
    config_id: i64,
    path: &str,
) -> Result<Option<(String, Vec<u8>)>> {
    validate_path(path)?;
    let client = get_file_client(db, Some(config_id)).await?;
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
    use super::*;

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
