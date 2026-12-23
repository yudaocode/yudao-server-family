package websocket

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/gorilla/websocket"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/mq"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/web"
)

type fakeBackend struct {
	tokens map[string]*security.LoginUser
}

func (b fakeBackend) CheckAccessToken(_ context.Context, token string) (*security.LoginUser, error) {
	if user, ok := b.tokens[token]; ok {
		copied := *user
		return &copied, nil
	}
	return nil, exception.New(exception.Unauthorized)
}

func (fakeBackend) HasAnyPermissions(context.Context, *security.LoginUser, int64, ...string) (bool, error) {
	return true, nil
}

func (fakeBackend) ValidTenant(context.Context, int64) error { return nil }

func (fakeBackend) GetDeptDataPermission(context.Context, int64, int64) (datapermission.DeptDataPermission, error) {
	return datapermission.DeptDataPermission{All: true}, nil
}

// recorder 记下监听收到的消息。
type recorder struct {
	mu       sync.Mutex
	received []string
	sessions []*Session
}

func (*recorder) Type() string { return "echo" }

func (r *recorder) OnMessage(session *Session, content *string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	text := "<nil>"
	if content != nil {
		text = *content
	}
	r.received = append(r.received, text)
	r.sessions = append(r.sessions, session)
}

func (r *recorder) all() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]string(nil), r.received...)
}

type testServer struct {
	url     string
	handler *Handler
	sender  *Sender
	echo    *recorder
}

func newTestServer(t *testing.T) *testServer {
	t.Helper()
	gin.SetMode(gin.TestMode)
	backend := fakeBackend{tokens: map[string]*security.LoginUser{
		"a1": {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
		"a2": {ID: 2, UserType: enums.UserTypeAdmin, TenantID: 1},
		"b3": {ID: 3, UserType: enums.UserTypeAdmin, TenantID: 2},
		"m4": {ID: 4, UserType: enums.UserTypeMember, TenantID: 1},
	}}
	router := gin.New()
	router.Use(web.CORS(), web.Authenticate(backend))
	manager := NewSessionManager()
	echo := &recorder{}
	handler := NewHandler(manager, echo)
	handler.Register(router)
	server := httptest.NewServer(router)
	t.Cleanup(func() {
		handler.Shutdown()
		server.Close()
	})
	return &testServer{url: server.URL, handler: handler, sender: NewSender(manager), echo: echo}
}

// client 测试用的连接：读协程把收到的消息与最后的错误放进通道（gorilla 读超时后连接不能再用）。
type client struct {
	conn     *websocket.Conn
	messages chan string
	closed   chan error
}

func (s *testServer) dial(t *testing.T, query string) *client {
	t.Helper()
	before := len(s.handler.manager.all())
	conn, response, err := websocket.DefaultDialer.Dial("ws"+strings.TrimPrefix(s.url, "http")+Path+"?"+query, nil)
	if err != nil {
		t.Fatalf("dial %s: %v %v", query, err, response)
	}
	t.Cleanup(func() { _ = conn.Close() })
	c := &client{conn: conn, messages: make(chan string, 16), closed: make(chan error, 1)}
	go func() {
		for {
			_, data, err := conn.ReadMessage()
			if err != nil {
				c.closed <- err
				return
			}
			c.messages <- string(data)
		}
	}()
	// 等会话登记完成：握手返回时服务端可能还没加入管理（替换旧连接时总数不变，只等到不少于原数）
	waitFor(t, func() bool { return len(s.handler.manager.all()) >= before })
	return c
}

func (c *client) send(t *testing.T, messageType int, data []byte) {
	t.Helper()
	if err := c.conn.WriteMessage(messageType, data); err != nil {
		t.Fatal(err)
	}
}

func waitFor(t *testing.T, ok func() bool) {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for !ok() {
		if time.Now().After(deadline) {
			t.Fatal("等待超时")
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func read(t *testing.T, c *client) string {
	t.Helper()
	select {
	case message := <-c.messages:
		return message
	case err := <-c.closed:
		t.Fatalf("连接已断开: %v", err)
	case <-time.After(3 * time.Second):
		t.Fatal("等待消息超时")
	}
	return ""
}

// readNothing 在 wait 内没有收到消息。
func readNothing(t *testing.T, c *client, wait time.Duration) {
	t.Helper()
	select {
	case message := <-c.messages:
		t.Fatalf("不应收到消息: %s", message)
	case <-time.After(wait):
	}
}

func readClose(t *testing.T, c *client) *websocket.CloseError {
	t.Helper()
	for {
		select {
		case <-c.messages:
		case err := <-c.closed:
			var closeErr *websocket.CloseError
			if !errors.As(err, &closeErr) {
				t.Fatalf("应收到关闭帧: %v", err)
			}
			return closeErr
		case <-time.After(3 * time.Second):
			t.Fatal("等待关闭帧超时")
		}
	}
}

func TestHandshakeFailures(t *testing.T) {
	server := newTestServer(t)
	upgrade := map[string]string{"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
		"Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}
	with := func(changes map[string]string) map[string]string {
		headers := map[string]string{}
		for k, v := range upgrade {
			headers[k] = v
		}
		for k, v := range changes {
			if v == "-" {
				delete(headers, k)
			} else {
				headers[k] = v
			}
		}
		return headers
	}
	cases := []struct {
		name, method, query string
		headers             map[string]string
		status              int
		body, header        string
	}{
		{"匿名不升级", "GET", "", upgrade, 200, "", ""},
		{"无效令牌按匿名", "GET", "token=bad", upgrade, 200, "", ""},
		{"匿名的其它方法", "POST", "", upgrade, 200, "", ""},
		{"登录后的其它方法", "POST", "token=a1", upgrade, 405, "", "Allow=GET,CONNECT"},
		{"登录后的 HEAD", "HEAD", "token=a1", upgrade, 405, "", "Allow=GET,CONNECT"},
		{"会员令牌不比对用户类型", "GET", "token=m4", with(map[string]string{"Upgrade": "-"}), 400, `Can "Upgrade" only to "WebSocket".`, ""},
		{"Upgrade 不区分大小写但须整值相等", "GET", "token=a1", with(map[string]string{"Upgrade": "websocket, h2c"}), 400, `Can "Upgrade" only to "WebSocket".`, ""},
		{"Connection 只认 Upgrade 与 upgrade", "GET", "token=a1", with(map[string]string{"Connection": "UPGRADE"}), 400, `"Connection" must be "upgrade".`, ""},
		{"缺 Sec-WebSocket-Key", "GET", "token=a1", with(map[string]string{"Sec-WebSocket-Key": "-"}), 400, "", ""},
		{"版本不是 13", "GET", "token=a1", with(map[string]string{"Sec-WebSocket-Version": "8"}), 426, "", "Sec-WebSocket-Version=13"},
		{"缺版本", "GET", "token=a1", with(map[string]string{"Sec-WebSocket-Version": "-"}), 426, "", "Sec-WebSocket-Version=13"},
		{"Key 不是 16 字节的 Base64（Tomcat 不校验）", "GET", "token=a1", with(map[string]string{"Sec-WebSocket-Key": "x"}), 400, "", ""},
	}
	for _, item := range cases {
		request, _ := http.NewRequest(item.method, server.url+Path+"?"+item.query, nil)
		for k, v := range item.headers {
			request.Header.Set(k, v)
		}
		response, err := http.DefaultClient.Do(request)
		if err != nil {
			t.Fatalf("%s: %v", item.name, err)
		}
		body, _ := io.ReadAll(response.Body)
		_ = response.Body.Close()
		if response.StatusCode != item.status || string(body) != item.body || response.Header.Get("Content-Type") != "" {
			t.Errorf("%s: HTTP %d %q Content-Type=%q", item.name, response.StatusCode, body, response.Header.Get("Content-Type"))
		}
		if name, value, ok := strings.Cut(item.header, "="); ok && response.Header.Get(name) != value {
			t.Errorf("%s: %s=%q", item.name, name, response.Header.Get(name))
		}
	}
}

func TestPingAndDispatch(t *testing.T) {
	server := newTestServer(t)
	conn := server.dial(t, "token=a1")
	send := func(text string) { conn.send(t, websocket.TextMessage, []byte(text)) }
	send("ping")
	if got := read(t, conn); got != "pong" {
		t.Fatalf("ping 回 %q", got)
	}
	// 解析失败、类型为空、没有监听、空消息：只记日志，不回包，连接保持
	for _, text := range []string{"", " ping", "{", "null", `[1]`, `{"content":"x"}`, `{"type":""}`, `{"type":"none"}`, `{"type":"echo","content":{}}`} {
		send(text)
	}
	send(`{"type":"echo","content":"{\"a\":1}","other":1}`)
	send(`{"type":"echo"}`)
	send(`{"type":"echo","content":7}`)
	send("ping")
	if got := read(t, conn); got != "pong" {
		t.Fatalf("ping 回 %q", got)
	}
	waitFor(t, func() bool { return len(server.echo.all()) == 3 })
	if got := strings.Join(server.echo.all(), "|"); got != `{"a":1}|<nil>|7` {
		t.Fatalf("监听收到 %s", got)
	}
	if session := server.echo.sessions[0]; session.UserID() != 1 || session.TenantID() != 1 || session.UserType() != enums.UserTypeAdmin {
		t.Fatalf("会话用户 %+v", session.user)
	}
}

func TestSenderTenantFilter(t *testing.T) {
	server := newTestServer(t)
	a1 := server.dial(t, "token=a1")
	a2 := server.dial(t, "token=a2")
	b3 := server.dial(t, "token=b3")
	m4 := server.dial(t, "token=m4")
	waitFor(t, func() bool { return len(server.handler.manager.all()) == 4 })
	tenant1, tenant2 := int64(1), int64(2)
	// 按用户类型、限定租户：只发给租户 1 的管理员；content 是 JSON 文本，信封再序列化一次
	if _, err := server.sender.SendObjectToUserType(&tenant1, enums.UserTypeAdmin, "notice-push", map[string]any{"title": "<中>"}); err != nil {
		t.Fatal(err)
	}
	want := `{"type":"notice-push","content":"{\"title\":\"<中>\"}"}`
	for _, conn := range []*client{a1, a2} {
		if got := read(t, conn); got != want {
			t.Fatalf("收到 %s", got)
		}
	}
	readNothing(t, b3, 100*time.Millisecond)
	readNothing(t, m4, 100*time.Millisecond)
	// 指定用户但租户不符：不发
	server.sender.Send(&tenant2, enums.UserTypeAdmin, 1, "x", nil)
	readNothing(t, a1, 100*time.Millisecond)
	// 租户为空：不过滤；content 为 null 照写
	server.sender.Send(nil, enums.UserTypeAdmin, 3, "x", nil)
	if got := read(t, b3); got != `{"type":"x","content":null}` {
		t.Fatalf("收到 %s", got)
	}
	// 指定会话：校验租户
	var b3Session *Session
	for _, session := range server.handler.manager.all() {
		if session.UserID() == 3 {
			b3Session = session
		}
	}
	content := "c"
	server.sender.SendToSession(&tenant1, b3Session.ID(), "y", &content)
	readNothing(t, b3, 100*time.Millisecond)
	server.sender.SendToSession(&tenant2, b3Session.ID(), "y", &content)
	if got := read(t, b3); got != `{"type":"y","content":"c"}` {
		t.Fatalf("收到 %s", got)
	}
	// 总线上没有消息类型的消息照常投递
	server.sender.receive(nil, mq.Push{UserType: new(enums.UserTypeAdmin), TenantID: new(web.Long(2)), Content: &content})
	if got := read(t, b3); got != `{"type":null,"content":"c"}` {
		t.Fatalf("收到 %s", got)
	}
}

func TestClientIDReplace(t *testing.T) {
	server := newTestServer(t)
	first := server.dial(t, "token=a1&clientId=tab-1")
	other := server.dial(t, "token=a1&clientId=tab-2")
	invalid := server.dial(t, "token=a1&clientId=bad.id")
	waitFor(t, func() bool { return len(server.handler.manager.all()) == 3 })
	_ = server.dial(t, "token=a1&clientId=tab-1")
	closeErr := readClose(t, first)
	if closeErr.Code != CloseReplaced || closeErr.Text != "REPLACED" {
		t.Fatalf("关闭帧 %v", closeErr)
	}
	waitFor(t, func() bool { return len(server.handler.manager.all()) == 3 })
	// 不合法的 clientId 按没有处理：再连一个同样不合法的不替换
	_ = server.dial(t, "token=a1&clientId=bad.id")
	waitFor(t, func() bool { return len(server.handler.manager.all()) == 4 })
	server.sender.Send(nil, enums.UserTypeAdmin, 1, "x", nil)
	for _, conn := range []*client{other, invalid} {
		if got := read(t, conn); got != `{"type":"x","content":null}` {
			t.Fatalf("收到 %s", got)
		}
	}
}

func TestCloseCodes(t *testing.T) {
	server := newTestServer(t)
	cases := []struct {
		name        string
		messageType int
		data        []byte
		code        int
		reason      string
	}{
		{"二进制消息", websocket.BinaryMessage, []byte{1}, 1003, reasonBinaryRefuse},
		{"超过 8192 个字符", websocket.TextMessage, []byte(strings.Repeat("a", 8193)), 1009, reasonTextTooBig},
		{"中文超过 8192 个字符", websocket.TextMessage, []byte(strings.Repeat("中", 8193)), 1009, reasonTextTooBig},
		{"补充平面字符按两个码元计", websocket.TextMessage, []byte(strings.Repeat("😀", 4097)), 1009, reasonTextTooBig},
		{"无效 UTF-8", websocket.TextMessage, []byte{'a', 0xff}, 1007, reasonInvalidUTF8},
	}
	for _, item := range cases {
		conn := server.dial(t, "token=a1")
		conn.send(t, item.messageType, item.data)
		if closeErr := readClose(t, conn); closeErr.Code != item.code || closeErr.Text != item.reason {
			t.Errorf("%s: %v", item.name, closeErr)
		}
	}
	// 恰好 8192 个字符照常处理
	conn := server.dial(t, "token=a1")
	text := `{"type":"echo","content":"` + strings.Repeat("中", maxTextChars-len(`{"type":"echo","content":""}`)) + `"}`
	conn.send(t, websocket.TextMessage, []byte(text))
	waitFor(t, func() bool { return len(server.echo.all()) == 1 })
}

func TestShutdownClosesSessions(t *testing.T) {
	server := newTestServer(t)
	conn := server.dial(t, "token=a1")
	done := make(chan struct{})
	go func() {
		server.handler.Shutdown()
		close(done)
	}()
	if closeErr := readClose(t, conn); closeErr.Code != websocket.CloseGoingAway {
		t.Fatalf("关闭帧 %v", closeErr)
	}
	select {
	case <-done:
	case <-time.After(3 * time.Second):
		t.Fatal("Shutdown 没有等到读循环退出")
	}
	if n := len(server.handler.manager.all()); n != 0 {
		t.Fatalf("仍有 %d 个会话", n)
	}
}
