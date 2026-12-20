//! 业务枚举与错误码，对应 Java `cn.iocoder.yudao.module.infra.enums`：每个枚举一个文件，按 Java 枚举名的
//! snake_case 命名，内容是与 Java 取值相同的常量；`dict_types` 对应 `DictTypeConstants`，错误码见 `error_code`。

pub(crate) mod api_error_log_process_status;
pub(crate) mod codegen_scene;
pub(crate) mod codegen_template_type;
pub(crate) mod codegen_vo_type;
pub(crate) mod config_type;
pub(crate) mod dict_types;
pub(crate) mod error_code;
pub(crate) mod job_log_status;
pub(crate) mod job_status;
