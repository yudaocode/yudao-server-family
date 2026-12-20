package websocket

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/gin-gonic/gin"
	"github.com/gorilla/websocket"

	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/web"
)

const (
	// Path 连接地址（yudao.websocket.path），不在 /admin-api 下，不过租户守卫。
	Path = "/infra/ws"
	// clientIDParameter 客户端编号参数（WebSocketFrameworkUtils.PARAMETER_CLIENT_ID）。
	clientIDParameter = "clientId"
	// maxTextChars 文本消息的上限：Tomcat 的 maxTextMessageBufferSize 默认 8192 个字符（UTF-16 码元），Spring 的
	// TextWebSocketHandler 不支持分片消息，超出时 Tomcat 以 1009 关闭。
	maxTextChars = 8192
	// maxFrameBytes 读取的字节上限：之内的文本按解码后的 UTF-16 码元数判断（8192 个码元最多 24576 字节），超出这个
	// 字节数时由 gorilla 以 1009 关闭、不带原因。
	maxFrameBytes = 64 << 10
	// supportedVersion Tomcat 支持的协议版本（AbstractHandshakeHandler#getSupportedVersions）。
	supportedVersion = "13"
	// Tomcat 10.1.55 LocalStrings 里的关闭原因。
	reasonTextTooBig   = "The decoded text message was too big for the output buffer and the endpoint does not support partial messages"
	reasonInvalidUTF8  = "A WebSocket text frame was received that could not be decoded to UTF-8 because it contained invalid byte sequences"
	reasonBinaryRefuse = "Binary messages not supported"
)

var clientIDPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)

// Listener 按消息类型处理客户端发来的消息（WebSocketMessageListener）。content 是信封里的 content 原文，
// 为 nil 或空串时 Java 解析得到 null。
type Listener interface {
	Type() string
	OnMessage(session *Session, content *string)
}

// Handler /infra/ws 的握手与消息处理（WebSocketHttpRequestHandler、LoginUserHandshakeInterceptor、
// WebSocketSessionHandlerDecorator、JsonWebSocketMessageHandler）。
type Handler struct {
	manager   *SessionManager
	listeners map[string]Listener
	upgrader  websocket.Upgrader
	ids       atomic.Uint64
	conns     sync.WaitGroup
	recheck   *security.Rechecker
}

// StartRecheck 每隔 interval 用建连令牌复核全部会话，令牌失效的移出索引后以 4401 TOKEN_INVALID 关闭（家族差异，
// 见 security.TokenCheck）；复核出错的保留。只在开始对外服务前调用一次，Shutdown 时停止。
func (h *Handler) StartRecheck(interval time.Duration, check security.TokenCheck) {
	h.recheck = security.StartRechecker(interval, func(ctx context.Context) { h.Recheck(ctx, check) })
}

// Recheck 复核一轮：已在关闭中的会话跳过。
func (h *Handler) Recheck(ctx context.Context, check security.TokenCheck) {
	for _, session := range h.manager.all() {
		if ctx.Err() != nil {
			return
		}
		if session.closing.Load() || security.TokenStillValid(ctx, check, session.token, "WebSocket", session.id) {
			continue
		}
		slog.Info("推送连接的令牌已失效，关闭连接", "kind", "WebSocket", "session", session.id, "userId", session.user.ID)
		h.manager.remove(session)
		session.close(CloseTokenInvalid, ReasonTokenInvalid)
	}
}

// NewHandler 创建处理器；同一类型有多个监听时后登记的生效（Java 按类型放进 HashMap）。
func NewHandler(manager *SessionManager, listeners ...Listener) *Handler {
	h := &Handler{manager: manager, listeners: map[string]Listener{}}
	for _, listener := range listeners {
		h.listeners[listener.Type()] = listener
	}
	h.upgrader = websocket.Upgrader{
		// allowedOriginPatterns("*")：任何来源都可以连接
		CheckOrigin: func(*http.Request) bool { return true },
		// Tomcat 支持 permessage-deflate，客户端请求时协商
		EnableCompression: true,
		// Spring 已校验过的条件之外，gorilla 只会因 Sec-WebSocket-Key 不是 16 字节的 Base64 拒绝（Tomcat 不校验），
		// 这时与 Spring 的其它握手失败一样只回状态码
		Error: func(w http.ResponseWriter, _ *http.Request, status int, _ error) {
			writeStatus(w, status, "")
		},
	}
	return h
}

// Register 登记连接地址。Spring 的 WebSocket 处理器按路径匹配、不限方法，Spring Security 对这个路径整体放行
// （WebSocketAuthorizeRequestsCustomizer），所以所有方法都进握手处理。
func (h *Handler) Register(router gin.IRoutes) {
	router.Any(Path, h.handshake)
}

// Shutdown 停止服务时关闭全部会话（1001），并等待读循环退出。
func (h *Handler) Shutdown() {
	h.recheck.Stop()
	for _, session := range h.manager.all() {
		session.close(websocket.CloseGoingAway, "")
	}
	h.conns.Wait()
}

// handshake 依 Java 的顺序处理握手：LoginUserHandshakeInterceptor 取不到登录用户时不升级（拦截器返回 false，
// 响应 200、无响应体）；之后按 AbstractHandshakeHandler#doHandshake 校验方法、Upgrade、Connection、
// Sec-WebSocket-Key 与版本。
func (h *Handler) handshake(c *gin.Context) {
	user := web.LoginUser(c)
	if user == nil {
		writeStatus(c.Writer, http.StatusOK, "")
		return
	}
	request := c.Request
	switch {
	case request.Method != http.MethodGet:
		// Set.of(GET, CONNECT) 的迭代顺序随 JVM 而定，这里固定为 GET,CONNECT
		c.Writer.Header().Set("Allow", "GET,CONNECT")
		writeStatus(c.Writer, http.StatusMethodNotAllowed, "")
		return
	case !strings.EqualFold(request.Header.Get("Upgrade"), "WebSocket"):
		writeStatus(c.Writer, http.StatusBadRequest, `Can "Upgrade" only to "WebSocket".`)
		return
	case !connectionUpgrade(request.Header.Values("Connection")):
		writeStatus(c.Writer, http.StatusBadRequest, `"Connection" must be "upgrade".`)
		return
	case len(request.Header.Values("Sec-WebSocket-Key")) == 0:
		writeStatus(c.Writer, http.StatusBadRequest, "")
		return
	case request.Header.Get("Sec-WebSocket-Version") != supportedVersion:
		c.Writer.Header().Set("Sec-WebSocket-Version", supportedVersion)
		writeStatus(c.Writer, http.StatusUpgradeRequired, "")
		return
	}
	clientID := ""
	if value, ok := web.Parameter(c, clientIDParameter); ok && clientIDPattern.MatchString(value) {
		clientID = value
	}
	// CORS 中间件写在响应头上的值随 101 响应带出
	conn, err := h.upgrader.Upgrade(c.Writer, request, c.Writer.Header().Clone())
	if err != nil {
		return
	}
	session := &Session{id: strconv.FormatUint(h.ids.Add(1)-1, 16), conn: conn, user: *user, clientID: clientID,
		token: web.ObtainAuthorization(c)}
	session.user.VisitTenantID = nil
	h.conns.Add(1)
	defer h.conns.Done()
	h.closeReplaced(session)
	h.manager.add(session)
	defer h.manager.remove(session)
	defer func() { _ = conn.Close() }()
	h.readLoop(session)
}

// closeReplaced 同一用户、同一 clientId、同一租户的旧会话先移除，再以 4001 REPLACED 关闭。
func (h *Handler) closeReplaced(session *Session) {
	if session.clientID == "" {
		return
	}
	for _, old := range h.manager.userSessions(session.user.UserType, session.user.ID) {
		if old.clientID != session.clientID || old.user.TenantID != session.user.TenantID {
			continue
		}
		h.manager.remove(old)
		old.close(CloseReplaced, "REPLACED")
	}
}

func (h *Handler) readLoop(session *Session) {
	session.conn.SetReadLimit(maxFrameBytes)
	for {
		messageType, data, err := session.conn.ReadMessage()
		if err != nil {
			var closeErr *websocket.CloseError
			if !errors.As(err, &closeErr) && !errors.Is(err, websocket.ErrReadLimit) {
				slog.Debug("WebSocket 连接断开", "session", session.id, "error", err)
			}
			return
		}
		if session.closing.Load() {
			continue
		}
		switch messageType {
		case websocket.BinaryMessage:
			// TextWebSocketHandler#handleBinaryMessage
			session.close(websocket.CloseUnsupportedData, reasonBinaryRefuse)
		case websocket.TextMessage:
			switch {
			case !utf8.Valid(data):
				session.close(websocket.CloseInvalidFramePayloadData, reasonInvalidUTF8)
			case utf16Len(data) > maxTextChars:
				session.close(websocket.CloseMessageTooBig, reasonTextTooBig)
			default:
				h.handleText(session, data)
			}
		}
	}
}

// handleText JsonWebSocketMessageHandler#handleTextMessage：空消息跳过；`ping` 回 `pong`；其余按 {type, content}
// 解析后交给对应类型的监听。解析失败、类型为空、没有监听都只记日志，连接保持、不回包。
func (h *Handler) handleText(session *Session, data []byte) {
	if len(data) == 0 {
		return
	}
	if string(data) == "ping" {
		if err := session.sendText("pong"); err != nil {
			slog.Error("WebSocket 回复 pong 失败", "session", session.id, "error", err)
		}
		return
	}
	var envelope struct {
		Type    *string `json:"type"`
		Content *string `json:"content"`
	}
	if err := web.DecodeJSON(data, &envelope); err != nil {
		slog.Error("WebSocket 消息解析失败", "session", session.id, "error", err)
		return
	}
	if envelope.Type == nil || *envelope.Type == "" {
		slog.Error("WebSocket 消息类型为空", "session", session.id)
		return
	}
	listener := h.listeners[*envelope.Type]
	if listener == nil {
		slog.Error("WebSocket 消息没有对应的监听", "session", session.id, "type", *envelope.Type)
		return
	}
	defer func() {
		if recovered := recover(); recovered != nil {
			slog.Error("WebSocket 消息处理异常", "session", session.id, "type", *envelope.Type, "panic", recovered)
		}
	}()
	listener.OnMessage(session, envelope.Content)
}

// connectionUpgrade HttpHeaders#getConnection 按逗号拆分、去空白后，含 `Upgrade` 或 `upgrade`（区分大小写）。
func connectionUpgrade(values []string) bool {
	for _, value := range values {
		for _, token := range strings.Split(value, ",") {
			if token = strings.TrimSpace(token); token == "Upgrade" || token == "upgrade" {
				return true
			}
		}
	}
	return false
}

// writeStatus 只写状态码与可选的纯文本（Spring 直接写响应体，不设 Content-Type）。
func writeStatus(w http.ResponseWriter, status int, body string) {
	w.Header()["Content-Type"] = nil
	w.WriteHeader(status)
	if body != "" {
		_, _ = w.Write([]byte(body))
	}
}

func utf16Len(data []byte) int {
	n := 0
	for _, r := range string(data) {
		n += utf16.RuneLen(r)
	}
	return n
}
