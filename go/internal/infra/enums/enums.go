// Package enums 是 infra 模块的错误码与枚举，对应 Java module/infra/enums。
package enums

import "yudao-server-family/go/internal/framework/exception"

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
	DataSourceConfigNotExists    = exception.ErrorCode{Code: 1_001_007_000, Msg: "数据源配置不存在"}
	DataSourceConfigNotOK        = exception.ErrorCode{Code: 1_001_007_001, Msg: "数据源配置不正确，无法进行连接"}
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

// APIErrorLogProcessStatus ApiErrorLogProcessStatusEnum：API 错误日志的处理状态。
const (
	APIErrorLogProcessInit   = 0 // 未处理
	APIErrorLogProcessDone   = 1 // 已处理
	APIErrorLogProcessIgnore = 2 // 已忽略
)
