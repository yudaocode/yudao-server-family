//! 图片验证码引擎，对应 AJ-Captcha 2.0.0（含 yudao 补充的 `pictureWord`）。
//!
//! 引擎只依赖 [`CaptchaStore`]，Redis 适配在 [`crate::redis`]。HTTP 接口、开关与登录时的二次校验在 system。
//! 素材在 `resources/captcha/`，取自 Java 基线 `yudao-module-system/src/main/resources/images`（MIT）。
//! 字体内置 `resources/captcha/fonts/` 下 Noto Sans SC、Noto Sans 的 Bold 子集（SIL OFL 1.1，许可文本同目录），
//! 只含验证码用到的汉字、`芋道源码` 与可打印 ASCII，最小 Linux 部署无需安装系统字体。

pub(crate) mod codec;
mod draw;
mod engine;

use std::path::PathBuf;

use ab_glyph::FontArc;
pub use engine::{
    CAPTCHA_INVALID, CaptchaType, Generated, RepError, check, generate, verification,
};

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

/// 内置中文字体：Noto Sans SC Bold 子集（SIL OFL 1.1）。
const EMBEDDED_CJK_FONT: &[u8] =
    include_bytes!("../../resources/captcha/fonts/NotoSansSC-Bold-captcha.ttf");
/// 内置拉丁字体：Noto Sans Bold 子集（SIL OFL 1.1）。
const EMBEDDED_LATIN_FONT: &[u8] =
    include_bytes!("../../resources/captcha/fonts/NotoSans-Bold-captcha.ttf");

/// 启动时加载好的验证码资源。
pub struct CaptchaAssets {
    pub mode: CaptchaMode,
    pub water_mark: String,
    pub water_mark_font: Option<FontArc>,
    pub word_font: Option<FontArc>,
    pub picture_font: Option<FontArc>,
}

/// 配置了字体文件时必须能加载（否则启动失败），未配置时用内置字体。
fn load(configured: Option<&PathBuf>, embedded: &'static [u8], purpose: &str) -> Result<FontArc> {
    match configured {
        Some(path) => {
            let font = draw::load_font(path).ok_or_else(|| {
                crate::common::exception::Error::internal(format!(
                    "验证码字体（{purpose}）无法加载：{}",
                    path.display()
                ))
            })?;
            tracing::info!(path = %path.display(), purpose, "验证码字体");
            Ok(font)
        }
        None => FontArc::try_from_slice(embedded).map_err(|error| {
            crate::common::exception::Error::internal(format!("内置验证码字体无效：{error}"))
        }),
    }
}

/// 字体里缺字形的字符（ab_glyph 对缺失字符返回 0 号字形）。
fn missing_glyphs(font: &FontArc, text: &str) -> Vec<char> {
    use ab_glyph::Font;
    text.chars()
        .filter(|c| !c.is_whitespace() && font.glyph_id(*c).0 == 0)
        .collect()
}

impl CaptchaAssets {
    /// 加载字体。配置的字体文件读不了时返回错误（启动失败），不静默降级。
    pub fn load(config: &CaptchaConfig) -> Result<Self> {
        let cjk = load(config.font.as_ref(), EMBEDDED_CJK_FONT, "水印与文字点选")?;
        let picture = load(
            config.picture_font.as_ref(),
            EMBEDDED_LATIN_FONT,
            "图片文字",
        )?;
        let missing = missing_glyphs(&cjk, &config.water_mark);
        if !missing.is_empty() {
            tracing::warn!(
                ?missing,
                "验证码水印含字体里没有的字符，这些字符不会显示；可用 YUDAO_CAPTCHA_FONT 指定完整字体"
            );
        }
        Ok(Self {
            mode: config.mode,
            water_mark: config.water_mark.clone(),
            water_mark_font: Some(cjk.clone()),
            word_font: Some(cjk),
            picture_font: Some(picture),
        })
    }
}
