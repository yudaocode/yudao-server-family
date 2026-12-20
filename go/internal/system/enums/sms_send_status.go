package enums

// SmsSendStatusEnum：短信的发送状态。
const (
	SmsSendStatusInit    = 0  // 初始化
	SmsSendStatusSuccess = 10 // 发送成功
	SmsSendStatusFailure = 20 // 发送失败
	SmsSendStatusIgnore  = 30 // 忽略，即不发送
)
