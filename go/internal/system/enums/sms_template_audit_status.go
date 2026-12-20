package enums

// SmsTemplateAuditStatusEnum：短信模板在渠道侧的审核状态。
const (
	SmsTemplateAuditStatusChecking = 1 // 审核中
	SmsTemplateAuditStatusSuccess  = 2 // 审核通过
	SmsTemplateAuditStatusFail     = 3 // 审核不通过
)
