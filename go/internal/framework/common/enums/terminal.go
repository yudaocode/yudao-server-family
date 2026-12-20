package enums

// TerminalEnum：终端。
const (
	TerminalUnknown           = 0  // 未知，无法解析终端时使用
	TerminalWechatMiniProgram = 10 // 微信小程序
	TerminalWechatWap         = 11 // 微信公众号
	TerminalH5                = 20 // H5 网页
	TerminalApp               = 31 // 手机 App
)
