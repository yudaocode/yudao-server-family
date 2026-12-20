//! 启动时加载的验证码资源：配置的字体文件或内置字体。

use std::path::PathBuf;

use ab_glyph::FontArc;

use super::config::{CaptchaConfig, CaptchaMode};
use super::draw;
use crate::common::exception::Result;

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
pub(super) fn missing_glyphs(font: &FontArc, text: &str) -> Vec<char> {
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
