// Package enums 是 infra 模块的错误码与枚举，对应 Java module/infra/enums。
package enums

import "yudao-server-family/go/internal/framework/common/exception"

// 错误码，数值与文案与 Java ErrorCodeConstants 一致（只列出已用到的项）。
var (
	ConfigNotExists              = exception.ErrorCode{Code: 1_001_000_001, Msg: "参数配置不存在"}
	ConfigKeyDuplicate           = exception.ErrorCode{Code: 1_001_000_002, Msg: "参数配置 key 重复"}
	ConfigCanNotDeleteSystemType = exception.ErrorCode{Code: 1_001_000_003, Msg: "不能删除类型为系统内置的参数配置"}
	ConfigGetValueErrorIfVisible = exception.ErrorCode{Code: 1_001_000_004, Msg: "获取参数配置失败，原因：不允许获取不可见配置"}
	APIErrorLogNotFound          = exception.ErrorCode{Code: 1_001_002_000, Msg: "API 错误日志不存在"}
	APIErrorLogProcessed         = exception.ErrorCode{Code: 1_001_002_001, Msg: "API 错误日志已处理"}
	FileNotExists                = exception.ErrorCode{Code: 1_001_003_001, Msg: "文件不存在"}
	FileIsEmpty                  = exception.ErrorCode{Code: 1_001_003_002, Msg: "文件为空"}
	FilePathInvalid              = exception.ErrorCode{Code: 1_001_003_003, Msg: "文件路径不正确"}
	FileTypeNotAllowed           = exception.ErrorCode{Code: 1_001_003_004, Msg: "不支持的文件类型"}
	FileConfigNotExists          = exception.ErrorCode{Code: 1_001_006_000, Msg: "文件配置不存在"}
	FileConfigDeleteFailMaster   = exception.ErrorCode{Code: 1_001_006_001, Msg: "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件"}
	JobNotExists                 = exception.ErrorCode{Code: 1_001_001_000, Msg: "定时任务不存在"}
	JobHandlerExists             = exception.ErrorCode{Code: 1_001_001_001, Msg: "定时任务的处理器已经存在"}
	JobChangeStatusInvalid       = exception.ErrorCode{Code: 1_001_001_002, Msg: "只允许修改为开启或者关闭状态"}
	JobChangeStatusEquals        = exception.ErrorCode{Code: 1_001_001_003, Msg: "定时任务已经处于该状态，无需修改"}
	JobUpdateOnlyNormalStatus    = exception.ErrorCode{Code: 1_001_001_004, Msg: "只有开启状态的任务，才可以修改"}
	JobCronExpressionValid       = exception.ErrorCode{Code: 1_001_001_005, Msg: "CRON 表达式不正确"}
	JobHandlerBeanNotExists      = exception.ErrorCode{Code: 1_001_001_006, Msg: "定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写"}
	DataSourceConfigNotExists    = exception.ErrorCode{Code: 1_001_007_000, Msg: "数据源配置不存在"}
	DataSourceConfigNotOK        = exception.ErrorCode{Code: 1_001_007_001, Msg: "数据源配置不正确，无法进行连接"}

	// 代码生成（1_001_004_002 被「表定义已经存在」与「导入的字段不存在」共用，Java 原样如此）
	CodegenTableExists                  = exception.ErrorCode{Code: 1_001_004_002, Msg: "表定义已经存在"}
	CodegenImportTableNull              = exception.ErrorCode{Code: 1_001_004_001, Msg: "导入的表不存在"}
	CodegenImportColumnsNull            = exception.ErrorCode{Code: 1_001_004_002, Msg: "导入的字段不存在"}
	CodegenTableNotExists               = exception.ErrorCode{Code: 1_001_004_004, Msg: "表定义不存在"}
	CodegenColumnNotExists              = exception.ErrorCode{Code: 1_001_004_005, Msg: "字段义不存在"}
	CodegenSyncNoneChange               = exception.ErrorCode{Code: 1_001_004_007, Msg: "同步失败，不存在改变"}
	CodegenTableInfoTableCommentIsNull  = exception.ErrorCode{Code: 1_001_004_008, Msg: "数据库的表注释未填写"}
	CodegenTableInfoColumnCommentIsNull = exception.ErrorCode{Code: 1_001_004_009, Msg: "数据库的表字段({})注释未填写"}
	CodegenMasterTableNotExists         = exception.ErrorCode{Code: 1_001_004_010, Msg: "主表(id={})定义不存在，请检查"}
	CodegenSubColumnNotExists           = exception.ErrorCode{Code: 1_001_004_011, Msg: "子表的字段(id={})不存在，请检查"}
	CodegenMasterGenerationFailNoSub    = exception.ErrorCode{Code: 1_001_004_012, Msg: "主表生成代码失败，原因：它没有子表"}
	CodegenMasterTableNameDuplicate     = exception.ErrorCode{Code: 1_001_004_013, Msg: "主子表规范化类名({})重复，请调整主表或子表类名"}
	CodegenMasterTableFieldDuplicate    = exception.ErrorCode{Code: 1_001_004_014, Msg: "主子表属性名({})重复，请调整主表字段、子表类名或关联关系"}
)

// FileStorage FileStorageEnum：文件存储器。
const (
	FileStorageDB    = 1
	FileStorageLocal = 10
	FileStorageFTP   = 11
	FileStorageSFTP  = 12
	FileStorageS3    = 20
)

// ConfigType ConfigTypeEnum：参数配置的类型。
const (
	ConfigTypeSystem = 1 // 系统内置
	ConfigTypeCustom = 2 // 自定义
)

// JobStatus JobStatusEnum：定时任务的状态。
const (
	JobStatusInit   = 0 // 初始化（Java 创建过程中短暂出现）
	JobStatusNormal = 1 // 开启
	JobStatusStop   = 2 // 暂停
)

// JobLogStatus JobLogStatusEnum：执行日志的状态。
const (
	JobLogStatusRunning = 0 // 运行中
	JobLogStatusSuccess = 1 // 成功
	JobLogStatusFailure = 2 // 失败
)

// DictTypeConstants：导出 Excel 的字典列用到的字典类型。
const (
	DictTypeUserType                 = "user_type"
	DictTypeJobStatus                = "infra_job_status"
	DictTypeJobLogStatus             = "infra_job_log_status"
	DictTypeAPIErrorLogProcessStatus = "infra_api_error_log_process_status"
	DictTypeConfigType               = "infra_config_type"
	DictTypeBooleanString            = "infra_boolean_string"
	DictTypeOperateType              = "infra_operate_type"
)

// APIErrorLogProcessStatus ApiErrorLogProcessStatusEnum：API 错误日志的处理状态。
const (
	APIErrorLogProcessInit   = 0 // 未处理
	APIErrorLogProcessDone   = 1 // 已处理
	APIErrorLogProcessIgnore = 2 // 已忽略
)
