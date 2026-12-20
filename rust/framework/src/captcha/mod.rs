//! 图片验证码引擎，对应 AJ-Captcha 2.0.0（含 yudao 补充的 `pictureWord`）。
//!
//! 引擎只依赖 [`CaptchaStore`]，Redis 适配在 [`crate::redis`]。HTTP 接口、开关与登录时的二次校验在 system。
//! 素材在 `resources/captcha/`，取自 Java 基线 `yudao-module-system/src/main/resources/images`（MIT）。
//! 字体内置 `resources/captcha/fonts/` 下 Noto Sans SC、Noto Sans 的 Bold 子集（SIL OFL 1.1，许可文本同目录），
//! 只含验证码用到的汉字、`芋道源码` 与可打印 ASCII，最小 Linux 部署无需安装系统字体。

mod assets;
pub(crate) mod codec;
mod config;
mod draw;
mod engine;

pub use assets::CaptchaAssets;
pub use config::{CaptchaConfig, CaptchaMode, CaptchaStore};
pub use engine::{
    CAPTCHA_INVALID, CaptchaType, Generated, RepError, check, generate, verification,
};
