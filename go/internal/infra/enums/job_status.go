package enums

// JobStatus JobStatusEnum：定时任务的状态。
const (
	JobStatusInit   = 0 // 初始化（Java 创建过程中短暂出现）
	JobStatusNormal = 1 // 开启
	JobStatusStop   = 2 // 暂停
)
