//! 模块的运行配置，对应 Java `yudao.*`、`aj.captcha.*` 中本模块用到的项。

use std::time::Duration;

use yudao_framework::captcha::CaptchaConfig;

/// System 模块的运行配置，对应 Java `yudao.*` 中本模块用到的项。
#[derive(Debug, Clone)]
pub struct SystemConfig {
    /// 登录是否校验验证码，对应 `yudao.captcha.enable`（默认 `true`）。
    pub captcha_enable: bool,
    /// 验证码生成与校验，对应 `aj.captcha.*`。
    pub captcha: CaptchaConfig,
    /// 短信验证码，对应 `yudao.sms-code.*`。
    pub sms_code: SmsCodeConfig,
    /// 仅供测试：短信渠道的请求全部改发到这个基地址（如 `http://127.0.0.1:8080`），路径、查询串、
    /// 请求头与签名不变。server 不从环境变量读取。
    pub sms_api_base_override: Option<String>,
    /// 仅供测试：社交平台（钉钉、企业微信、微信）的服务端请求全部改发到这个基地址，路径与查询串不变，`Host` 头保留
    /// 原域名。server 仅接受 E2E 提供的宿主环回端口。
    pub social_api_base_override: Option<String>,
}

impl Default for SystemConfig {
    fn default() -> Self {
        Self {
            captcha_enable: true,
            captcha: CaptchaConfig::default(),
            sms_code: SmsCodeConfig::default(),
            sms_api_base_override: None,
            social_api_base_override: None,
        }
    }
}

/// 短信验证码配置，对应 Java `SmsCodeProperties`（`yudao.sms-code.*`）。
///
/// 时间与次数的默认值取 Java `application.yaml` 与 `SmsCodeProperties` 的默认值。验证码范围默认
/// `100000`–`999999`（6 位随机数）：Java `application.yaml` 为方便测试配成固定的 `9999`，不作为默认值。
#[derive(Debug, Clone)]
pub struct SmsCodeConfig {
    /// 过期时间，`expire-times`（10 分钟）。
    pub expire_times: Duration,
    /// 同一手机号、同一场景的发送间隔，`send-frequency`（1 分钟）。
    pub send_frequency: Duration,
    /// 每个手机号每日发送上限，`send-maximum-quantity-per-day`（10）。
    pub send_maximum_quantity_per_day: i32,
    /// 每个 IP 每日发送上限，`send-maximum-quantity-per-ip-per-day`（20）。
    pub send_maximum_quantity_per_ip_per_day: i32,
    /// 每个 IP 每小时发送上限，`send-maximum-quantity-per-ip-per-hour`（10）。
    pub send_maximum_quantity_per_ip_per_hour: i32,
    /// 每条验证码允许的错误次数，`validate-maximum-quantity`（5）。
    pub validate_maximum_quantity: i32,
    /// 验证码最小值（含），`begin-code`。
    pub begin_code: u32,
    /// 验证码最大值（含），`end-code`；位数决定验证码长度（左补 0）。
    pub end_code: u32,
}

impl Default for SmsCodeConfig {
    fn default() -> Self {
        Self {
            expire_times: Duration::from_secs(10 * 60),
            send_frequency: Duration::from_secs(60),
            send_maximum_quantity_per_day: 10,
            send_maximum_quantity_per_ip_per_day: 20,
            send_maximum_quantity_per_ip_per_hour: 10,
            validate_maximum_quantity: 5,
            begin_code: 100_000,
            end_code: 999_999,
        }
    }
}
