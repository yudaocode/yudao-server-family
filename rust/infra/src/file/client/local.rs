//! LOCAL 存储器，对应 Java `LocalFileClient`。
//!
//! Java 只做词法检查：`Path.normalize` 之后 `startsWith(basePath)`，不解析符号链接，
//! 基础路径内指向外部的链接仍会被跟随读写。这里在同样的词法检查之上，把所有操作
//! 落到**解析后的真实基础目录**下：
//! - 写：逐级创建目录，中间目录若是符号链接，必须解析回基础目录内；先写同目录临时文件
//!   （`create_new`，不跟随已有链接），再 `rename` 覆盖目标。目标本身是符号链接时替换链接，
//!   不写入链接指向的文件。
//! - 读：完整解析目标后必须仍在基础目录内，且是普通文件；不是普通文件按不存在（404）处理。
//! - 删：解析父目录后必须在基础目录内，删除的是目录项本身（是链接就删链接，目录递归删除，同
//!   `FileUtil.del`，不存在视为成功）。
//! - 经符号链接越界一律按系统异常（词法检查不通过的 `..`、绝对路径仍是 `FILE_PATH_INVALID`）。
//!
//! 边界：基础路径由持有 `infra:file-config:*` 权限的管理员配置，与 Java 相同，本模块
//! 只保证不逃出**已声明的**基础路径，不限制基础路径本身指向哪里；检查与使用之间仍有
//! 文件系统层面的竞争窗口，需要部署侧保证基础目录不被其它低权限进程改写。

use std::io::ErrorKind;
use std::path::{Component, Path, PathBuf};

use tokio::io::AsyncWriteExt;
use yudao_framework::{Error, Result};

use crate::enums::error_code::FILE_PATH_INVALID;
use crate::file::path::validate_path;

pub(super) struct LocalStore {
    base: PathBuf,
}

fn invalid() -> Error {
    Error::service(FILE_PATH_INVALID)
}

/// 经符号链接走出基础目录：系统异常（Java 不解析链接、会跟随，见 DIFF.md）。
fn escaped() -> Error {
    Error::internal("路径经符号链接越出基础目录")
}

fn io(error: std::io::Error) -> Error {
    Error::internal(error)
}

impl LocalStore {
    pub(super) fn new(base_path: &str) -> Result<Self> {
        let base = Path::new(base_path);
        let base = if base.is_absolute() {
            base.to_path_buf()
        } else {
            std::env::current_dir().map_err(io)?.join(base)
        };
        Ok(Self {
            base: normalize(&base),
        })
    }

    /// 词法检查（Java `getFilePath`），返回相对基础目录的路径。
    pub(super) fn relative(&self, path: &str) -> Result<PathBuf> {
        validate_path(path)?;
        let file = normalize(&self.base.join(path));
        let relative = file.strip_prefix(&self.base).map_err(|_| invalid())?;
        if relative.as_os_str().is_empty()
            || relative
                .components()
                .any(|component| !matches!(component, Component::Normal(_)))
        {
            return Err(invalid());
        }
        Ok(relative.to_path_buf())
    }

    /// 解析后的真实基础目录；不存在时 `None`（`create` 为真时先创建）。
    async fn real_base(&self, create: bool) -> Result<Option<PathBuf>> {
        if create {
            tokio::fs::create_dir_all(&self.base).await.map_err(io)?;
        }
        match tokio::fs::canonicalize(&self.base).await {
            Ok(base) => Ok(Some(base)),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
            Err(error) => Err(io(error)),
        }
    }

    pub(super) async fn write(&self, path: &str, content: &[u8]) -> Result<()> {
        let relative = self.relative(path)?;
        let Some(base) = self.real_base(true).await? else {
            return Err(Error::internal("基础路径不存在"));
        };
        let name = relative.file_name().ok_or_else(invalid)?.to_owned();
        let mut dir = base.clone();
        if let Some(parent) = relative.parent() {
            for component in parent.components() {
                dir = enter_dir(&base, &dir.join(component)).await?;
            }
        }
        let temp = dir.join(format!(
            ".yudao-upload-{}.tmp",
            uuid::Uuid::new_v4().simple()
        ));
        let written = async {
            let mut file = tokio::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&temp)
                .await?;
            file.write_all(content).await?;
            file.flush().await?;
            drop(file);
            tokio::fs::rename(&temp, dir.join(&name)).await
        }
        .await;
        if let Err(error) = written {
            let _ = tokio::fs::remove_file(&temp).await;
            return Err(io(error));
        }
        Ok(())
    }

    /// 读文件；不存在或不是普通文件时 `None`。
    pub(super) async fn read(&self, path: &str) -> Result<Option<Vec<u8>>> {
        let relative = self.relative(path)?;
        let Some(base) = self.real_base(false).await? else {
            return Ok(None);
        };
        let file = match tokio::fs::canonicalize(base.join(&relative)).await {
            Ok(file) => file,
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(io(error)),
        };
        if !file.starts_with(&base) {
            return Err(escaped());
        }
        if !tokio::fs::metadata(&file)
            .await
            .is_ok_and(|meta| meta.is_file())
        {
            return Ok(None);
        }
        match tokio::fs::read(&file).await {
            Ok(content) => Ok(Some(content)),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
            Err(error) => Err(io(error)),
        }
    }

    /// 删除目录项；不存在视为成功（幂等，便于失败后重试）。
    pub(super) async fn delete(&self, path: &str) -> Result<()> {
        let relative = self.relative(path)?;
        let Some(base) = self.real_base(false).await? else {
            return Ok(());
        };
        let name = relative.file_name().ok_or_else(invalid)?;
        let parent = base.join(relative.parent().unwrap_or(Path::new("")));
        let parent = match tokio::fs::canonicalize(&parent).await {
            Ok(parent) => parent,
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(()),
            Err(error) => return Err(io(error)),
        };
        if !parent.starts_with(&base) {
            return Err(escaped());
        }
        // `FileUtil.del`：文件与符号链接只删目录项本身，目录递归删除，不存在视为成功
        let target = parent.join(name);
        let removed = match tokio::fs::symlink_metadata(&target).await {
            Ok(meta) if meta.is_dir() => tokio::fs::remove_dir_all(&target).await,
            Ok(_) => tokio::fs::remove_file(&target).await,
            Err(error) => Err(error),
        };
        match removed {
            Ok(()) => Ok(()),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(()),
            Err(error) => Err(io(error)),
        }
    }
}

/// 进入（必要时创建）一级目录，返回解析后的真实路径；不能解析到基础目录之外。
async fn enter_dir(base: &Path, dir: &Path) -> Result<PathBuf> {
    match tokio::fs::create_dir(dir).await {
        Ok(()) => {}
        Err(error) if error.kind() == ErrorKind::AlreadyExists => {}
        Err(error) => return Err(io(error)),
    }
    let real = tokio::fs::canonicalize(dir).await.map_err(io)?;
    if !real.starts_with(base) {
        return Err(escaped());
    }
    if !tokio::fs::metadata(&real).await.map_err(io)?.is_dir() {
        return Err(Error::internal(format!(
            "上传目录被同名文件占用：{}",
            dir.display()
        )));
    }
    Ok(real)
}

/// 词法规范化（`Path.normalize`），不访问文件系统。
fn normalize(path: &Path) -> PathBuf {
    let mut result = PathBuf::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                result.pop();
            }
            other => result.push(other),
        }
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_root() -> PathBuf {
        let root = std::env::temp_dir().join(format!(
            "yudao-local-store-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(&root).unwrap();
        root
    }

    #[test]
    fn lexical_check() {
        let store = LocalStore::new("/tmp/base").unwrap();
        assert_eq!(store.relative("a/b.png").unwrap(), PathBuf::from("a/b.png"));
        assert!(store.relative("../x").is_err());
        assert!(store.relative("/etc/passwd").is_err());
        assert!(store.relative("").is_err());
    }

    /// `FileUtil.del`：记录路径在磁盘上是目录时递归删除。
    #[tokio::test]
    async fn delete_removes_directory_recursively() {
        let root = temp_root();
        let store = LocalStore::new(root.to_str().unwrap()).unwrap();
        store.write("dir/inner/x.txt", b"x").await.unwrap();
        store.delete("dir").await.unwrap();
        assert!(!root.join("dir").exists());
        store.delete("dir").await.unwrap();
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn symlinks_cannot_escape_base() {
        use std::os::unix::fs::symlink;
        let root = temp_root();
        let base = root.join("base");
        let outside = root.join("outside");
        std::fs::create_dir_all(&base).unwrap();
        std::fs::create_dir_all(&outside).unwrap();
        std::fs::write(outside.join("secret.txt"), b"secret").unwrap();
        symlink(&outside, base.join("escape")).unwrap();
        symlink(outside.join("secret.txt"), base.join("link.txt")).unwrap();
        let store = LocalStore::new(base.to_str().unwrap()).unwrap();

        // 普通读写删
        store.write("d/e/a.txt", b"hello").await.unwrap();
        assert_eq!(
            store.read("d/e/a.txt").await.unwrap().as_deref(),
            Some(&b"hello"[..])
        );
        store.write("d/e/a.txt", b"again").await.unwrap();
        assert_eq!(
            store.read("d/e/a.txt").await.unwrap().as_deref(),
            Some(&b"again"[..])
        );
        store.delete("d/e/a.txt").await.unwrap();
        store.delete("d/e/a.txt").await.unwrap();
        assert_eq!(store.read("d/e/a.txt").await.unwrap(), None);
        assert_eq!(store.read("missing/x.txt").await.unwrap(), None);

        // 目录链接指向外部：读、写、删都拒绝
        assert!(store.write("escape/new.txt", b"x").await.is_err());
        assert!(!outside.join("new.txt").exists());
        assert!(store.read("escape/secret.txt").await.is_err());
        assert!(store.delete("escape/secret.txt").await.is_err());
        assert!(outside.join("secret.txt").exists());

        // 文件链接指向外部：读拒绝；写替换链接本身，不改外部文件；删只删链接
        assert!(store.read("link.txt").await.is_err());
        store.write("link.txt", b"replaced").await.unwrap();
        assert_eq!(
            std::fs::read(outside.join("secret.txt")).unwrap(),
            b"secret"
        );
        assert!(
            !std::fs::symlink_metadata(base.join("link.txt"))
                .unwrap()
                .file_type()
                .is_symlink()
        );
        symlink(outside.join("secret.txt"), base.join("link2.txt")).unwrap();
        store.delete("link2.txt").await.unwrap();
        assert!(outside.join("secret.txt").exists());

        // 基础目录内部的链接允许
        symlink(base.join("d"), base.join("inner")).unwrap();
        store.write("inner/b.txt", b"in").await.unwrap();
        assert_eq!(std::fs::read(base.join("d/b.txt")).unwrap(), b"in");

        // 基础目录本身是链接（如 macOS 的 /tmp）可以正常使用
        symlink(&base, root.join("base-link")).unwrap();
        let linked = LocalStore::new(root.join("base-link").to_str().unwrap()).unwrap();
        assert_eq!(
            linked.read("d/b.txt").await.unwrap().as_deref(),
            Some(&b"in"[..])
        );
        std::fs::remove_dir_all(&root).unwrap();
    }
}
