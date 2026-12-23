// Package websocket infra 的 WebSocket 能力（Java module-infra 的 websocket、api/websocket）：对 system 的发送入口
// 与演示用的消息监听。
package websocket

import (
	"log/slog"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/web"
	framework "yudao-server-family/go/internal/framework/websocket"
)

// SenderAPI WebSocketSenderApiImpl：委托给框架的发送器；sender 为 nil（yudao.websocket.enable=false）时不发送、不报错。
type SenderAPI struct {
	sender *framework.Sender
}

// NewSenderAPI 创建发送入口，sender 可以为 nil。
func NewSenderAPI(sender *framework.Sender) SenderAPI {
	return SenderAPI{sender: sender}
}

// SendObject 发给指定用户类型的全部在线连接。
func (a SenderAPI) SendObject(tenantID *int64, userType int, messageType string, content any) error {
	if a.sender == nil {
		return nil
	}
	_, err := a.sender.SendObjectToUserType(tenantID, userType, messageType, content)
	return err
}

// DemoListener DemoWebSocketMessageListener：处理 demo-message-send，转发为 demo-message-receive。
type DemoListener struct {
	sender *framework.Sender
}

// NewDemoListener 创建演示监听。
func NewDemoListener(sender *framework.Sender) DemoListener {
	return DemoListener{sender: sender}
}

// Type 监听的消息类型。
func (DemoListener) Type() string { return "demo-message-send" }

// demoReceive DemoReceiveMessage。
type demoReceive struct {
	FromUserID web.Long `json:"fromUserId"`
	Text       *string  `json:"text"`
	Single     bool     `json:"single"`
}

// OnMessage content 按 DemoSendMessage（toUserId、text）解析：有 toUserId 时单发给这个管理员，否则群发给全部
// 管理员，都限定在发送者会话的租户内（Java 在会话租户下执行监听）。content 为空时 Java 取到 null 后空指针，
// 只记日志。
func (l DemoListener) OnMessage(session *framework.Session, content *string) {
	if content == nil || *content == "" {
		slog.Error("WebSocket 演示消息内容为空", "session", session.ID())
		return
	}
	var request struct {
		ToUserID *int64  `json:"toUserId"`
		Text     *string `json:"text"`
	}
	if err := web.DecodeJSON([]byte(*content), &request); err != nil {
		slog.Error("WebSocket 演示消息解析失败", "session", session.ID(), "error", err)
		return
	}
	tenantID := session.TenantID()
	receive := demoReceive{FromUserID: web.Long(session.UserID()), Text: request.Text}
	var err error
	if request.ToUserID != nil {
		receive.Single = true
		_, err = l.sender.SendObject(&tenantID, enums.UserTypeAdmin, *request.ToUserID, "demo-message-receive", receive)
	} else {
		_, err = l.sender.SendObjectToUserType(&tenantID, enums.UserTypeAdmin, "demo-message-receive", receive)
	}
	if err != nil {
		slog.Error("WebSocket 演示消息发送失败", "session", session.ID(), "error", err)
	}
}
