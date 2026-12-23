package sse

import (
	"bufio"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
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

type testServer struct {
	server  *httptest.Server
	handler *Handler
	manager *Manager
	sender  *Sender
}

func newTestServer(t *testing.T, config Config, tokens map[string]*security.LoginUser) *testServer {
	t.Helper()
	gin.SetMode(gin.TestMode)
	if tokens == nil {
		tokens = map[string]*security.LoginUser{
			"a1": {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
			"a2": {ID: 2, UserType: enums.UserTypeAdmin, TenantID: 1},
			"b3": {ID: 3, UserType: enums.UserTypeAdmin, TenantID: 2},
		}
	}
	config.Enable = true
	manager := NewManager(config.SendTimeout)
	handler := NewHandler(manager, config)
	router := gin.New()
	router.Use(web.Authenticate(fakeBackend{tokens: tokens}))
	handler.Register(router)
	server := httptest.NewServer(router)
	t.Cleanup(func() {
		handler.Shutdown()
		server.Close()
	})
	return &testServer{server: server, handler: handler, manager: manager,
		sender: NewSender(manager, config.SendTimeout, config.MaxSendFailures)}
}

func testConfig() Config {
	config := DefaultConfig()
	config.HeartbeatInterval = time.Hour
	config.SendTimeout = 200 * time.Millisecond
	return config
}

// stream 一条 SSE 响应，按空行切出事件。
type stream struct {
	response *http.Response
	reader   *bufio.Reader
	cancel   context.CancelFunc
}

func (s *testServer) connect(t *testing.T, token, query string) *stream {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	request, _ := http.NewRequestWithContext(ctx, http.MethodGet, s.server.URL+Path+"/connect?"+query, nil)
	if token != "" {
		request.Header.Set("Authorization", "Bearer "+token)
	}
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		cancel()
		t.Fatal(err)
	}
	result := &stream{response: response, reader: bufio.NewReader(response.Body), cancel: cancel}
	t.Cleanup(func() {
		cancel()
		_ = response.Body.Close()
	})
	return result
}

// next 读下一个事件的原文（含末尾空行）；超时或流结束时失败。
func (s *stream) next(t *testing.T) string {
	t.Helper()
	frame, err := s.read(2 * time.Second)
	if err != nil {
		t.Fatalf("读事件失败：%v（已读 %q）", err, frame)
	}
	return frame
}

func (s *stream) read(timeout time.Duration) (string, error) {
	type result struct {
		frame string
		err   error
	}
	done := make(chan result, 1)
	go func() {
		var b strings.Builder
		for {
			line, err := s.reader.ReadString('\n')
			b.WriteString(line)
			if err != nil {
				done <- result{b.String(), err}
				return
			}
			if line == "\n" {
				done <- result{b.String(), nil}
				return
			}
		}
	}()
	select {
	case r := <-done:
		return r.frame, r.err
	case <-time.After(timeout):
		return "", context.DeadlineExceeded
	}
}

// expectEnd 流在超时前结束。
func (s *stream) expectEnd(t *testing.T) {
	t.Helper()
	frame, err := s.read(2 * time.Second)
	if err != io.EOF || frame != "" {
		t.Fatalf("流应结束，得到 %q、%v", frame, err)
	}
}

// dataOf 取事件 data 行的 JSON。
func dataOf(t *testing.T, frame string) map[string]any {
	t.Helper()
	for _, line := range strings.Split(frame, "\n") {
		if strings.HasPrefix(line, "data:") {
			var value map[string]any
			if err := json.Unmarshal([]byte(strings.TrimPrefix(line, "data:")), &value); err != nil {
				t.Fatalf("data 不是 JSON：%q", line)
			}
			return value
		}
	}
	t.Fatalf("事件没有 data：%q", frame)
	return nil
}

func connectedID(t *testing.T, s *stream) string {
	t.Helper()
	frame := s.next(t)
	if !strings.HasPrefix(frame, "retry:5000\nevent:connected\ndata:{\"connectionId\":\"sse:") {
		t.Fatalf("首个事件不是 connected：%q", frame)
	}
	return dataOf(t, frame)["connectionId"].(string)
}

func TestEncode(t *testing.T) {
	text := `{"a":"中文\n"}`
	kind := "demo-sse-test"
	frame, err := encodeMessage(message{messageType: &kind, content: &text, eventID: new("e1"), timestamp: new(web.Long(1700000000000))})
	if err != nil {
		t.Fatal(err)
	}
	want := "event:demo-sse-test\nid:e1\ndata:{\"type\":\"demo-sse-test\",\"content\":\"{\\\"a\\\":\\\"中文\\\\n\\\"}\",\"eventId\":\"e1\",\"timestamp\":1700000000000}\n\n"
	if string(frame) != want {
		t.Errorf("message：\n%q\n%q", frame, want)
	}
	for kind, name := range map[string]string{"a\r\nb": "ab", " 　\t": "message", "\r\n": "message", " x": " x"} {
		frame, _ := encodeMessage(message{messageType: &kind, eventID: new("e")})
		if !strings.HasPrefix(string(frame), "event:"+name+"\nid:e\ndata:{\"type\":") {
			t.Errorf("类型 %q 的事件名：%q", kind, frame)
		}
	}
	frame, _ = encodeMessage(message{})
	if got := string(frame); got != "event:message\ndata:{\"type\":null,\"content\":null,\"eventId\":null,\"timestamp\":null}\n\n" {
		t.Errorf("字段都为 null：%q", got)
	}
	if got := string(encodeConnected("sse:x", 25000, 5000, 42)); got != "retry:5000\nevent:connected\ndata:{\"connectionId\":\"sse:x\",\"heartbeatInterval\":25000,\"retryInterval\":5000,\"serverTime\":42}\n\n" {
		t.Errorf("connected：%q", got)
	}
	if got := string(encodeClose(ReasonShutdown)); got != "event:close\ndata:{\"reason\":\"SHUTDOWN\",\"reconnect\":true,\"message\":\"服务端停机，请重连其它节点\"}\n\n" {
		t.Errorf("close：%q", got)
	}
	if got := string(encodeHeartbeat(7)); got != ":ping 7\n\n" {
		t.Errorf("heartbeat：%q", got)
	}
}

func TestConnectAndSend(t *testing.T) {
	s := newTestServer(t, testConfig(), nil)

	anonymous, err := http.Get(s.server.URL + Path + "/connect")
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(anonymous.Body)
	_ = anonymous.Body.Close()
	if anonymous.StatusCode != http.StatusOK || !strings.Contains(string(body), `"code":401`) {
		t.Errorf("未登录：%d %s", anonymous.StatusCode, body)
	}
	for _, query := range []string{"clientId=a.b", "clientId=" + strings.Repeat("x", 65), "clientId=a&clientId=b"} {
		bad := s.connect(t, "a1", query)
		body, _ := io.ReadAll(bad.response.Body)
		if bad.response.StatusCode != http.StatusBadRequest || len(body) != 0 || bad.response.Header.Get("Content-Type") != "" {
			t.Errorf("%s：%d %q %q", query, bad.response.StatusCode, body, bad.response.Header.Get("Content-Type"))
		}
	}

	a1 := s.connect(t, "a1", "clientId=")
	header := a1.response.Header
	if header.Get("Content-Type") != "text/event-stream;charset=UTF-8" || header.Get("Cache-Control") != "no-cache, no-transform" ||
		header.Get("X-Accel-Buffering") != "no" || header.Get("Connection") != "keep-alive" {
		t.Errorf("响应头：%v", header)
	}
	a1ID := connectedID(t, a1)
	a2 := s.connect(t, "a2", "")
	connectedID(t, a2)
	b3 := s.connect(t, "b3", "")
	b3ID := connectedID(t, b3)

	tenant1, tenant2 := int64(1), int64(2)
	admin := enums.UserTypeAdmin
	text := `{"x":1}`
	// 发给租户 1 的管理员 1：只有 a1 收到
	user1 := int64(1)
	eventID, err := s.sender.Send(&tenant1, "", &admin, &user1, "demo-sse-test", &text)
	if err != nil {
		t.Fatal(err)
	}
	frame := a1.next(t)
	if !strings.HasPrefix(frame, "event:demo-sse-test\nid:"+eventID+"\ndata:") || dataOf(t, frame)["content"] != text {
		t.Errorf("单发：%q", frame)
	}
	// 租户 1 的全部管理员：a1、a2 收到，b3 没有
	if _, err := s.sender.SendObjectToUserType(&tenant1, admin, "notice-push", map[string]int{"id": 9}); err != nil {
		t.Fatal(err)
	}
	for _, target := range []*stream{a1, a2} {
		if frame := target.next(t); dataOf(t, frame)["content"] != `{"id":9}` {
			t.Errorf("广播：%q", frame)
		}
	}
	// 指定连接但租户不符：不投递
	s.sender.Send(&tenant1, b3ID, nil, nil, "x", &text)
	s.sender.Send(&tenant2, b3ID, nil, nil, "only-b3", &text)
	if frame := b3.next(t); !strings.HasPrefix(frame, "event:only-b3\n") {
		t.Errorf("b3 应只收到 only-b3：%q", frame)
	}

	// 关闭：不在本节点 false，缺参 400，他人 403，自己的 true 并收到 close 事件
	if got := s.post(t, "a1", "connectionId=sse:none"); !strings.Contains(got, `"data":false`) {
		t.Errorf("未知连接：%s", got)
	}
	if got := s.post(t, "a1", ""); !strings.Contains(got, `"code":400`) || !strings.Contains(got, "connectionId") {
		t.Errorf("缺参：%s", got)
	}
	if got := s.post(t, "a2", "connectionId="+url.QueryEscape(a1ID)); !strings.Contains(got, `"code":403`) {
		t.Errorf("他人连接：%s", got)
	}
	if got := s.post(t, "a1", "connectionId="+url.QueryEscape(a1ID)); !strings.Contains(got, `"data":true`) {
		t.Errorf("关闭自己的连接：%s", got)
	}
	if frame := a1.next(t); frame != string(encodeClose(ReasonClientClose)) {
		t.Errorf("close 事件：%q", frame)
	}
	a1.expectEnd(t)
	if s.manager.get(a1ID) != nil {
		t.Error("关闭后仍在登记里")
	}
}

func (s *testServer) post(t *testing.T, token, query string) string {
	t.Helper()
	request, _ := http.NewRequest(http.MethodPost, s.server.URL+Path+"/close?"+query, nil)
	request.Header.Set("Authorization", "Bearer "+token)
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = response.Body.Close() }()
	body, _ := io.ReadAll(response.Body)
	return string(body)
}

func TestClientIDReplace(t *testing.T) {
	s := newTestServer(t, testConfig(), nil)
	old := s.connect(t, "a1", "clientId=tab-1")
	oldID := connectedID(t, old)
	other := s.connect(t, "a1", "clientId=tab-2")
	connectedID(t, other)
	fresh := s.connect(t, "a1", "clientId=tab-1")
	freshID := connectedID(t, fresh)
	if frame := old.next(t); frame != string(encodeClose(ReasonReplaced)) {
		t.Errorf("旧连接应收到 REPLACED：%q", frame)
	}
	old.expectEnd(t)
	if s.manager.get(oldID) != nil || s.manager.get(freshID) == nil {
		t.Error("顶替后的登记不对")
	}
	if got := len(s.manager.userConnections(nil, enums.UserTypeAdmin, 1)); got != 2 {
		t.Errorf("用户 1 应剩 2 条连接，得到 %d", got)
	}
}

func TestHeartbeatAndTokenExpiry(t *testing.T) {
	config := testConfig()
	config.HeartbeatInterval = 100 * time.Millisecond
	s := newTestServer(t, config, map[string]*security.LoginUser{
		"a1": {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
		"ex": {ID: 2, UserType: enums.UserTypeAdmin, TenantID: 1, ExpiresTime: time.Now().Add(250 * time.Millisecond)},
	})
	live := s.connect(t, "a1", "")
	if frame := live.next(t); !strings.Contains(frame, `"heartbeatInterval":100,`) {
		t.Errorf("connected：%q", frame)
	}
	if frame := live.next(t); !strings.HasPrefix(frame, ":ping ") || !strings.HasSuffix(frame, "\n\n") {
		t.Errorf("心跳：%q", frame)
	}
	expiring := s.connect(t, "ex", "")
	connectedID(t, expiring)
	for {
		frame := expiring.next(t)
		if strings.HasPrefix(frame, ":ping ") {
			continue
		}
		if frame != string(encodeClose(ReasonTokenInvalid)) {
			t.Errorf("令牌过期应收到 TOKEN_INVALID：%q", frame)
		}
		break
	}
	expiring.expectEnd(t)
}

func TestShutdown(t *testing.T) {
	s := newTestServer(t, testConfig(), nil)
	a1 := s.connect(t, "a1", "")
	connectedID(t, a1)
	s.handler.Shutdown()
	if frame := a1.next(t); frame != string(encodeClose(ReasonShutdown)) {
		t.Errorf("停机应收到 SHUTDOWN：%q", frame)
	}
	a1.expectEnd(t)
	rejected := s.connect(t, "a1", "")
	body, _ := io.ReadAll(rejected.response.Body)
	if rejected.response.StatusCode != http.StatusServiceUnavailable || len(body) != 0 {
		t.Errorf("停机后连接：%d %q", rejected.response.StatusCode, body)
	}
}

func TestClientDisconnectRemoves(t *testing.T) {
	s := newTestServer(t, testConfig(), nil)
	a1 := s.connect(t, "a1", "")
	id := connectedID(t, a1)
	a1.cancel()
	deadline := time.Now().Add(2 * time.Second)
	for s.manager.get(id) != nil {
		if time.Now().After(deadline) {
			t.Fatal("客户端断开后连接仍在登记里")
		}
		time.Sleep(10 * time.Millisecond)
	}
}

func TestEmitterTimeoutAborts(t *testing.T) {
	config := testConfig()
	config.EmitterTimeout = 150 * time.Millisecond
	s := newTestServer(t, config, nil)
	a1 := s.connect(t, "a1", "")
	id := connectedID(t, a1)
	a1.expectEnd(t)
	if s.manager.get(id) != nil {
		t.Error("超时后仍在登记里")
	}
}

// TestSkippedSendAborts 等锁超时计为失败并跳过，连续达到上限时移除；写出成功清零。
func TestSkippedSendAborts(t *testing.T) {
	manager := NewManager(10 * time.Millisecond)
	recorder := httptest.NewRecorder()
	connection := newConnection(1, enums.UserTypeAdmin, 1, "", time.Time{}, recorder, time.Second)
	if !manager.register(connection) {
		t.Fatal("登记失败")
	}
	sender := NewSender(manager, 10*time.Millisecond, 2)
	tenant, admin := int64(1), enums.UserTypeAdmin
	text := "t"
	sender.Send(&tenant, "", &admin, nil, "a", &text)
	if connection.failures.Load() != 0 || !strings.Contains(recorder.Body.String(), "event:a\n") {
		t.Fatalf("首条应写出：%q", recorder.Body.String())
	}
	connection.lock <- struct{}{}
	sender.Send(&tenant, "", &admin, nil, "b", &text)
	if connection.failures.Load() != 1 || manager.get(connection.id) == nil {
		t.Fatal("第一次跳过不应移除")
	}
	sender.Send(&tenant, "", &admin, nil, "c", &text)
	if manager.get(connection.id) != nil || !connection.closed.Load() {
		t.Fatal("连续失败达到上限应移除")
	}
	connection.unlock()
	if result := connection.send([]byte("x"), time.Millisecond); result != sendFailed {
		t.Errorf("移除后发送应失败：%v", result)
	}
}
