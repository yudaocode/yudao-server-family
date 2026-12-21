//! 图片验证码的 HTTP 接口，对应 Java `CaptchaController`。引擎在 `yudao_framework::captcha`。

pub(crate) mod handler;

pub(crate) use handler::admin_router;
