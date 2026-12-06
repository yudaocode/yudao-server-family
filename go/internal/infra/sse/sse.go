// Package sse infra 的 SSE 能力（Java module-infra 的 api/sse）：对 system 的发送入口。
package sse

// SenderAPI SseSenderApiImpl。SSE 还没有实现，等同 Java 的 yudao.sse.enable=false（基线默认值）：不发送、不报错。
type SenderAPI struct{}

// SendObject SSE 关闭时什么也不做。
func (SenderAPI) SendObject(*int64, int, string, any) error { return nil }
