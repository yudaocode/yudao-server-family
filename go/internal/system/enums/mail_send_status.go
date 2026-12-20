package enums

// MailSendStatusEnum：邮件的发送状态。
const (
	MailSendStatusInit    = 0  // 初始化
	MailSendStatusSuccess = 10 // 发送成功
	MailSendStatusFailure = 20 // 发送失败
	MailSendStatusIgnore  = 30 // 不发送
)
