package enums

// AuthQrcodeStatusEnum：扫码登录的状态。
const (
	AuthQrcodeStatusWaiting   = 0 // 等待手机确认
	AuthQrcodeStatusConfirmed = 1 // 手机已确认，等待电脑领取
)
