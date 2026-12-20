//! 验证码的存储接口与配置，对应 AJ `CaptchaCacheService` 与 `aj.captcha.*`。

use std::path::PathBuf;

use super::engine::CaptchaType;
use crate::common::exception::Result;
use crate::security::BoxFuture;

/// 验证码的键值存储（AJ `CaptchaCacheService`）。
pub trait CaptchaStore: Send + Sync {
    /// `SET key value EX seconds`
    fn set<'a>(&'a self, key: &'a str, value: &'a str, seconds: u64) -> BoxFuture<'a, Result<()>>;
    /// 原子地读取并删除（`GETDEL`），同一 key 并发调用时只有一个拿到值。
    fn take<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<Option<String>>>;
    /// 删除，返回删除前是否存在。
    fn delete<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<bool>>;
}

/// 对应 `aj.captcha.type`：`blockPuzzle`/`clickWord`/`pictureWord` 只启用一种并忽略请求的类型；
/// `default` 按请求分发。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaptchaMode {
    Single(CaptchaType),
    Default,
}

impl CaptchaMode {
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "default" => Some(Self::Default),
            "blockPuzzle" => Some(Self::Single(CaptchaType::BlockPuzzle)),
            "clickWord" => Some(Self::Single(CaptchaType::ClickWord)),
            "pictureWord" => Some(Self::Single(CaptchaType::PictureWord)),
            _ => None,
        }
    }
}

/// 验证码配置，对应 `aj.captcha.*`。
#[derive(Debug, Clone)]
pub struct CaptchaConfig {
    pub mode: CaptchaMode,
    /// `water-mark`，默认 `芋道源码`
    pub water_mark: String,
    /// 中文字体文件（水印、文字点选）。未配置时用内置的 Noto Sans SC Bold 子集。
    pub font: Option<PathBuf>,
    /// 图片文字验证码的拉丁字体（Java 为 Arial Bold）。未配置时用内置的 Noto Sans Bold 子集。
    pub picture_font: Option<PathBuf>,
}

impl Default for CaptchaConfig {
    fn default() -> Self {
        Self {
            mode: CaptchaMode::Single(CaptchaType::BlockPuzzle),
            water_mark: "芋道源码".to_owned(),
            font: None,
            picture_font: None,
        }
    }
}
