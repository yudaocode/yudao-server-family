//! 文件，对应 Java `FileServiceImpl`、`FileMapper`。`infra_file` 忽略租户。
//!
//! 元数据（`infra_file`）与存储内容的一致性（Java 两步都不在事务里）：
//! - DB 存储器：`infra_file_content` 与 `infra_file` 的写入、删除放在同一个数据库事务；
//! - 外置存储（LOCAL、FTP、SFTP、S3）上传：先写存储再登记元数据；登记失败时补偿删除刚写入的对象，
//!   但同一 `(configId, path)` 还有在用记录、或本进程还有写过同一对象而未登记完的上传时不删（同日同名
//!   上传写同一个对象，见 [`PendingUploads`]）；补偿本身失败或无法确认引用时只记录错误日志，留下孤儿
//!   对象，不会留下指向不存在对象的记录；
//! - 删除：每个文件一个事务，锁住该记录（主键 `FOR UPDATE`）→ 标记删除（写 updater、update_time）→
//!   若没有其它在用记录引用同一对象再删存储 → 提交。存储删除失败则回滚，记录保持可见；存储已删但
//!   提交失败时记录仍在，各存储器的删除都幂等（不存在视为成功），重试即可收敛。批量删除先校验全部
//!   记录的路径与存储器配置，不通过时什么都不删；通过后逐个提交，中途存储失败时之前的已删除、之后的
//!   未处理；
//! - DB 存储的并发：上传事务先对 `infra_file_config` 配置行加共享锁，删除事务加排他锁。同一配置下
//!   的删除等进行中的上传提交后才检查引用（见 `delete_one`），删除期间新的上传等待，所以同路径
//!   “上传新记录”与“删除旧记录”不会把新内容一起标记删除；上传之间互不阻塞；
//! - 外部故障边界：外置存储不在事务里持锁做网络读写，并发的“同路径上传”与“删除旧记录”可能删掉
//!   刚覆盖写入的对象（Java 同样存在）；两个共享同一对象的记录被并发删除时可能都跳过存储删除，
//!   留下孤儿对象（不丢数据）；登记失败的补偿只与本进程的上传协调，多实例同时上传同日同名文件时，
//!   一个实例的补偿仍可能删掉另一实例刚写入、尚未登记的对象（首版单节点）；登记的 INSERT 已在数据库
//!   自动提交、客户端尚未收到结果时请求被取消（连接断开、超时）属于结果不确定：取消发生在 await 上时
//!   本次上传直接退出、不做补偿（对象保留，记录可能已登记，也可能留下孤儿对象），连接错误被当作登记
//!   失败时补偿会先查在用记录，查得到已提交的记录就保留对象。这一边界未做故障注入实测。

use std::collections::HashMap;
use std::sync::{Arc, LazyLock, Mutex};

use sea_orm::{
    ActiveValue::NotSet, ActiveValue::Set, ColumnTrait, ConnectionTrait, DatabaseConnection,
    EntityTrait, QueryFilter, QueryOrder, QuerySelect, TransactionTrait,
};
use sha2::{Digest, Sha256};
use tokio::sync::RwLock;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::{mark_deleted_by, not_deleted};
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::client::FileClient;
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
    // 从写存储到登记返回都算进行中，登记成功（已自动提交、可见）后才退出
    let pending = PENDING_UPLOADS.enter(client.id, &path);
    let url = {
        let _writing = pending.gate.read().await;
        client
            .upload(db, content, &path, &mime, operator.clone())
            .await?
    };
    // 取主键（PostgreSQL 序列）与插入任一步失败都补偿
    let registered = match yudao_framework::db::insert(db, record(url.clone())).await {
        Ok(insert) => insert.exec(db).await.map(|_| ()).map_err(Into::into),
        Err(error) => Err(error),
    };
    if let Err(error) = registered {
        compensate_upload(db, &client, &path, pending).await;
        return Err(error);
    }
    Ok(url)
}

/// 本进程外置存储上同一对象（`(configId, path)`）进行中的上传：从写存储开始，到登记返回为止。
///
/// 同日同名的上传写同一个对象（重复路径契约：多条记录共用对象，删到最后一条才删对象）。某次登记失败时，
/// 另一次上传可能已经写过这个对象、正在登记；只查在用记录看不到它，补偿删除后它登记成功的记录就指向
/// 不存在的对象。所以补偿还要求没有其它进行中的上传：
/// - 写存储期间持有 `gate` 读锁，补偿的“检查 + 删除”持有写锁：补偿删除时没有上传正在写，补偿结束后
///   才开始写的上传写的是新对象；
/// - 登记成功的上传在登记返回之后才减计数：补偿看到只剩自己时，其它上传要么尚未开始写，要么登记已经
///   可见，再查在用记录即可；
/// - 补偿在持有写锁期间减掉自己的计数（[`leave_exclusively`]），再释放写锁。若先放写锁、后减计数，
///   两个都登记失败的上传在多线程运行时里可能交错成：甲持锁看到乙、放锁，乙在甲减计数前拿到写锁也
///   看到甲，双方都保留对象而留下孤儿。持锁减计数后，同一对象的补偿依次进行，最后一个看到只剩自己、
///   删除对象。
///
/// 以上只在本进程内协调：另一实例的上传、以及 SQL 已自动提交而客户端收到结果前请求被取消（登记实际
/// 成功但本进程按失败或取消处理）的情形不在保证之内，见模块文档。
#[derive(Default)]
struct PendingUploads(Mutex<HashMap<ObjectKey, PendingObject>>);

/// `(configId, path)`。
type ObjectKey = (i64, String);

/// 一个对象上进行中的上传数与读写闸门。
///
/// `uploads` 是尚未退出的上传（补偿据此判断有没有其它上传）；`handles` 是仍存活的 [`PendingUpload`]，
/// 包括已退出、仍持写锁做检查与删除的补偿。条目到 `handles` 归零才移除，补偿期间新进入的上传一定拿到
/// 同一个闸门、等补偿结束才写。
struct PendingObject {
    uploads: usize,
    handles: usize,
    gate: Arc<RwLock<()>>,
}

static PENDING_UPLOADS: LazyLock<PendingUploads> = LazyLock::new(PendingUploads::default);

impl PendingUploads {
    fn enter(&self, config_id: i64, path: &str) -> PendingUpload<'_> {
        let key = (config_id, path.to_owned());
        let mut map = self
            .0
            .lock()
            .expect("上传登记表的锁不会中毒：持锁期间不 panic");
        let entry = map.entry(key.clone()).or_insert_with(|| PendingObject {
            uploads: 0,
            handles: 0,
            gate: Arc::new(RwLock::new(())),
        });
        entry.uploads += 1;
        entry.handles += 1;
        PendingUpload {
            uploads: self,
            gate: entry.gate.clone(),
            key,
            active: true,
        }
    }
}

/// 一次进行中的上传，离开作用域时退出（已由 [`leave_exclusively`] 退出的不再重复减计数）。
struct PendingUpload<'a> {
    uploads: &'a PendingUploads,
    gate: Arc<RwLock<()>>,
    key: ObjectKey,
    active: bool,
}

impl PendingUpload<'_> {
    /// 同一对象上还有本次之外进行中的上传。
    #[cfg(test)]
    fn has_others(&self) -> bool {
        let map = self
            .uploads
            .0
            .lock()
            .expect("上传登记表的锁不会中毒：持锁期间不 panic");
        map.get(&self.key).is_some_and(|entry| entry.uploads > 1)
    }

    /// 退出本次上传（只减 `uploads`，条目由 `Drop` 按 `handles` 清理），返回同一对象上是否还有其它
    /// 进行中的上传。
    fn leave(&mut self) -> bool {
        let mut map = self
            .uploads
            .0
            .lock()
            .expect("上传登记表的锁不会中毒：持锁期间不 panic");
        let Some(entry) = map.get_mut(&self.key) else {
            return false;
        };
        if self.active {
            self.active = false;
            entry.uploads -= 1;
        }
        entry.uploads > 0
    }
}

impl Drop for PendingUpload<'_> {
    fn drop(&mut self) {
        let mut map = self
            .uploads
            .0
            .lock()
            .expect("上传登记表的锁不会中毒：持锁期间不 panic");
        if let Some(entry) = map.get_mut(&self.key) {
            if self.active {
                entry.uploads -= 1;
            }
            entry.handles -= 1;
            if entry.handles == 0 {
                map.remove(&self.key);
            }
        }
    }
}

/// 持有写锁、已退出计数的补偿；先放写锁，再释放上传句柄。
struct Exclusive<'a> {
    _guard: tokio::sync::OwnedRwLockWriteGuard<()>,
    _pending: PendingUpload<'a>,
    /// 退出时同一对象上还有其它进行中的上传。
    others: bool,
}

/// 补偿的入口：拿到写锁后在持锁期间退出本次上传。
///
/// 写锁等正在写同一对象的上传写完，并挡住新的写入，直到调用方的检查与删除结束；退出计数在写锁内完成，
/// 下一个补偿拿到写锁时一定看得到这次退出。
async fn leave_exclusively(mut pending: PendingUpload<'_>) -> Exclusive<'_> {
    let guard = pending.gate.clone().write_owned().await;
    let others = pending.leave();
    Exclusive {
        _guard: guard,
        _pending: pending,
        others,
    }
}

/// 外置存储已写入、元数据登记失败：本进程没有其它进行中的同对象上传、也没有在用记录引用它时删除。
async fn compensate_upload<C: ConnectionTrait>(
    db: &C,
    client: &FileClient,
    path: &str,
    pending: PendingUpload<'_>,
) {
    let exclusive = leave_exclusively(pending).await;
    if exclusive.others {
        tracing::warn!(
            "[createFile][configId({}) path({path}) 登记失败，同一对象还有进行中的上传，保留对象]",
            client.id
        );
        return;
    }
    let shared = alive()
        .filter(Column::ConfigId.eq(client.id))
        .filter(Column::Path.eq(path))
        .one(db)
        .await;
    match shared {
        Ok(None) => {
            if let Err(error) = client.delete(db, path).await {
                tracing::error!(
                    "[createFile][configId({}) path({path}) 登记失败后补偿删除失败，留下孤儿对象：{error}]",
                    client.id
                );
            }
        }
        Ok(Some(_)) => tracing::warn!(
            "[createFile][configId({}) path({path}) 登记失败，同路径仍有在用记录，保留对象]",
            client.id
        ),
        Err(error) => tracing::error!(
            "[createFile][configId({}) path({path}) 登记失败且无法确认引用，保留对象：{error}]",
            client.id
        ),
    }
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

    /// 同一对象的进行中上传：计数按对象区分、离开后清理；补偿的写锁等正在写的上传写完。
    #[tokio::test]
    async fn pending_uploads_guard_shared_object() {
        let uploads = PendingUploads::default();
        let first = uploads.enter(1, "d/a.png");
        assert!(!first.has_others());
        let second = uploads.enter(1, "d/a.png");
        let other_path = uploads.enter(1, "d/b.png");
        let other_config = uploads.enter(2, "d/a.png");
        assert!(first.has_others() && second.has_others());
        assert!(!other_path.has_others() && !other_config.has_others());

        // 第二次上传正在写：第一次的补偿拿不到写锁
        let writing = second.gate.read().await;
        assert!(first.gate.try_write().is_err());
        drop(writing);
        let exclusive = first.gate.try_write().unwrap();
        // 补偿持锁期间，新的上传等到补偿结束才能写
        let third = uploads.enter(1, "d/a.png");
        assert!(third.gate.try_read().is_err());
        drop(exclusive);
        assert!(third.gate.try_read().is_ok());

        drop((second, third));
        assert!(!first.has_others());
        drop((first, other_path, other_config));
        assert!(uploads.0.lock().unwrap().is_empty());
    }

    /// 两个都登记失败的补偿：先拿到写锁的一方在锁内退出计数，后一方必然看到只剩自己而删除对象。
    /// 旧顺序（放锁后才减计数）下，后一方在先一方减计数前拿锁会同样看到对方，两边都保留对象。
    #[tokio::test]
    async fn both_failed_compensations_leave_exactly_one_deleter() {
        let uploads = PendingUploads::default();
        let first = uploads.enter(1, "d/a.png");
        let second = uploads.enter(1, "d/a.png");

        // 旧顺序的交错：甲持锁看到乙、放锁，乙在甲减计数前拿锁，同样看到甲
        {
            let exclusive = first.gate.write().await;
            assert!(first.has_others());
            drop(exclusive);
            let exclusive = second.gate.write().await;
            assert!(second.has_others(), "旧顺序：双方都会跳过补偿");
            drop(exclusive);
        }

        // 新顺序：同样的交错，甲在锁内退出
        let exclusive = leave_exclusively(first).await;
        assert!(exclusive.others, "乙仍在进行，甲保留对象");
        drop(exclusive);
        let exclusive = leave_exclusively(second).await;
        assert!(!exclusive.others, "甲已退出，乙是最后一个，删除对象");
        drop(exclusive);
        assert!(uploads.0.lock().unwrap().is_empty());
    }

    /// 补偿已退出计数、正在检查与删除时，新进入的上传拿到同一个闸门，等补偿结束才能写。
    #[tokio::test]
    async fn compensation_keeps_gate_until_finished() {
        let uploads = PendingUploads::default();
        let failed = uploads.enter(1, "d/a.png");
        let exclusive = leave_exclusively(failed).await;
        assert!(!exclusive.others);
        let next = uploads.enter(1, "d/a.png");
        assert!(!next.has_others(), "已退出的补偿不算进行中的上传");
        assert!(next.gate.try_read().is_err(), "补偿删除期间新上传不能写");
        drop(exclusive);
        assert!(next.gate.try_read().is_ok());
        drop(next);
        assert!(uploads.0.lock().unwrap().is_empty());
    }

    /// 多线程下同时补偿：每轮恰有一方看到只剩自己。
    #[tokio::test(flavor = "multi_thread", worker_threads = 4)]
    async fn concurrent_compensations_have_one_last() {
        static UPLOADS: LazyLock<PendingUploads> = LazyLock::new(PendingUploads::default);
        for round in 0..200 {
            let path = format!("d/{round}.png");
            let pending: Vec<_> = (0..4).map(|_| UPLOADS.enter(1, &path)).collect();
            let tasks: Vec<_> = pending
                .into_iter()
                .map(|pending| {
                    tokio::spawn(async move {
                        let exclusive = leave_exclusively(pending).await;
                        tokio::task::yield_now().await;
                        exclusive.others
                    })
                })
                .collect();
            let mut last = 0;
            for task in tasks {
                if !task.await.unwrap() {
                    last += 1;
                }
            }
            assert_eq!(last, 1, "第 {round} 轮");
        }
        assert!(UPLOADS.0.lock().unwrap().is_empty());
    }
}
