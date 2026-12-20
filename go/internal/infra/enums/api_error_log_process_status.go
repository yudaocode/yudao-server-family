package enums

// APIErrorLogProcessStatus ApiErrorLogProcessStatusEnum：API 错误日志的处理状态。
const (
	APIErrorLogProcessInit   = 0 // 未处理
	APIErrorLogProcessDone   = 1 // 已处理
	APIErrorLogProcessIgnore = 2 // 已忽略
)
