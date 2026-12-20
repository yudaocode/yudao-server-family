package enums

// CodegenTemplateTypeEnum：代码生成的模板类型。
const (
	CodegenTemplateTypeOne          = 1  // 单表（增删改查）
	CodegenTemplateTypeTree         = 2  // 树表（增删改查）
	CodegenTemplateTypeMasterNormal = 10 // 主子表：主表（标准模式）
	CodegenTemplateTypeMasterERP    = 11 // 主子表：主表（ERP 模式）
	CodegenTemplateTypeMasterInner  = 12 // 主子表：主表（内嵌模式）
	CodegenTemplateTypeSub          = 15 // 主子表：子表
)
