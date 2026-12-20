//! 业务枚举与错误码，对应 Java `cn.iocoder.yudao.module.system.enums`：每个枚举一个文件，按 Java 枚举名的
//! snake_case 命名，内容是与 Java 取值相同的常量；`dict_types` 对应 `DictTypeConstants`，错误码见 `error_code`。
//! 公共的 `CommonStatusEnum`、`UserTypeEnum` 在 `yudao_framework::common::enums`。

pub(crate) mod data_scope;
pub(crate) mod dict_types;
pub(crate) mod error_code;
pub(crate) mod login_log_type;
pub(crate) mod login_result;
pub(crate) mod mail_send_status;
pub(crate) mod menu_type;
pub(crate) mod role_code;
pub(crate) mod role_type;
pub(crate) mod sms_channel;
pub(crate) mod sms_receive_status;
pub(crate) mod sms_scene;
pub(crate) mod sms_send_status;
pub(crate) mod sms_template_audit_status;
pub(crate) mod social_type;
