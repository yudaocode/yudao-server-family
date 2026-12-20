//! Java `SmsSceneEnum`：场景编号 → 模板编码。

pub(crate) const MEMBER_LOGIN: i32 = 1;
pub(crate) const MEMBER_UPDATE_MOBILE: i32 = 2;
pub(crate) const MEMBER_UPDATE_PASSWORD: i32 = 3;
pub(crate) const MEMBER_RESET_PASSWORD: i32 = 4;
pub(crate) const MEMBER_REGISTER: i32 = 5;
pub(crate) const ADMIN_MEMBER_LOGIN: i32 = 21;
pub(crate) const ADMIN_MEMBER_REGISTER: i32 = 22;
pub(crate) const ADMIN_MEMBER_RESET_PASSWORD: i32 = 23;

pub(crate) const ALL: [i32; 8] = [
    MEMBER_LOGIN,
    MEMBER_UPDATE_MOBILE,
    MEMBER_UPDATE_PASSWORD,
    MEMBER_RESET_PASSWORD,
    MEMBER_REGISTER,
    ADMIN_MEMBER_LOGIN,
    ADMIN_MEMBER_REGISTER,
    ADMIN_MEMBER_RESET_PASSWORD,
];

pub(crate) fn template_code(scene: i32) -> Option<&'static str> {
    Some(match scene {
        MEMBER_LOGIN => "user-sms-login",
        MEMBER_UPDATE_MOBILE => "user-update-mobile",
        MEMBER_UPDATE_PASSWORD => "user-update-password",
        MEMBER_RESET_PASSWORD => "user-reset-password",
        MEMBER_REGISTER => "user-sms-register",
        ADMIN_MEMBER_LOGIN => "admin-sms-login",
        ADMIN_MEMBER_REGISTER => "admin-sms-register",
        ADMIN_MEMBER_RESET_PASSWORD => "admin-reset-password",
        _ => return None,
    })
}
