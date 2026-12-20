package apilog

// OperateTypeEnum：操作分类（访问日志的 operate_type，@ApiAccessLog 的 operateType）。
const (
	OperateOther  = 0
	OperateGet    = 1
	OperateCreate = 2
	OperateUpdate = 3
	OperateDelete = 4
	OperateExport = 5
	OperateImport = 6
)
