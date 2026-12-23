// Package sse infra 的 SSE 能力（Java module-infra 的 api/sse 与 controller/admin/sse）：对 system 的发送入口，
// 以及管理后台的配置查询、演示消息发送。
package sse

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	framework "yudao-server-family/go/internal/framework/sse"
	"yudao-server-family/go/internal/framework/web"
)

// demoMessageType 演示消息的类型（SseController.DEMO_MESSAGE_TYPE）。
const demoMessageType = "demo-sse-test"

// SenderAPI SseSenderApiImpl：sender 为 nil（yudao.sse.enable=false，基线默认值）时不发送、不报错。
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

// Handler 管理后台 - SSE。sender 为 nil 表示 SSE 关闭。
type Handler struct {
	config          framework.Config
	sender          *framework.Sender
	webSocketEnable bool
}

// NewHandler 创建处理器，webSocketEnable 只用于 get-config 的展示。
func NewHandler(config framework.Config, sender *framework.Sender, webSocketEnable bool) *Handler {
	return &Handler{config: config, sender: sender, webSocketEnable: webSocketEnable}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/infra/sse/get-config", web.Authenticated, h.getConfig, web.Result[SseConfigRespVO]())
	routes.Handle(http.MethodPost, "/infra/sse/send-demo", web.RequirePermission("infra:sse:send"), h.sendDemo, web.JSONBody[SseDemoSendReqVO](), web.Result[string]())
}

// SseConfigRespVO 管理后台 - SSE 配置 Response VO。SSE 关闭时没有 SseProperties，路径与间隔为 null。
type SseConfigRespVO struct {
	SseEnabled           bool      `json:"sseEnabled"`
	SsePath              *string   `json:"ssePath"`
	SseHeartbeatInterval *web.Long `json:"sseHeartbeatInterval"`
	SseRetryInterval     *web.Long `json:"sseRetryInterval"`
	WebsocketEnabled     bool      `json:"websocketEnabled"`
}

func (h *Handler) getConfig(c *gin.Context) {
	resp := SseConfigRespVO{SseEnabled: h.sender != nil, WebsocketEnabled: h.webSocketEnable}
	if h.sender != nil {
		path := framework.Path
		heartbeat, retry := web.Long(h.config.HeartbeatInterval.Milliseconds()), web.Long(h.config.RetryInterval.Milliseconds())
		resp.SsePath, resp.SseHeartbeatInterval, resp.SseRetryInterval = &path, &heartbeat, &retry
	}
	web.Success(c, resp)
}

// SseDemoSendReqVO 管理后台 - SSE 演示消息发送 Request VO。
type SseDemoSendReqVO struct {
	ToUserID *int64  `json:"toUserId"`
	Text     *string `json:"text" validate:"notempty,length=0-500" msg:"notempty=消息内容不能为空;length=消息内容不能超过 500 个字符"`
}

// demoReceive DemoReceiveMessage。
type demoReceive struct {
	FromUserID web.Long `json:"fromUserId"`
	Text       *string  `json:"text"`
	Single     bool     `json:"single"`
}

// sendDemo SseController#sendDemoMessage：先校验请求体，再判权限码，SSE 关闭时 501；没有 toUserId 时发给当前租户
// 全部管理员。返回事件编号。
func (h *Handler) sendDemo(c *gin.Context) {
	req, err := web.Bind[SseDemoSendReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err == nil && h.sender == nil {
		err = exception.Of(exception.NotImplemented.Code, "SSE 未开启，请配置 yudao.sse.enable=true")
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	var tenantID *int64
	if value, ok := ts.ID(); ok {
		tenantID = &value
	}
	content, err := web.Marshal(demoReceive{FromUserID: web.Long(web.LoginUser(c).ID), Text: req.Text, Single: req.ToUserID != nil})
	if err != nil {
		web.Fail(c, err)
		return
	}
	text := string(content)
	userType := enums.UserTypeAdmin
	eventID, err := h.sender.Send(tenantID, "", &userType, req.ToUserID, demoMessageType, &text)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, eventID)
}
