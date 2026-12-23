package provider

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
)

// fakePlatform 代替各平台的 httptest 服务，记录每次请求的 Host 与路径。
type fakePlatform struct {
	t       *testing.T
	srv     *httptest.Server
	mu      sync.Mutex
	calls   []string
	hosts   []string
	handler func(w http.ResponseWriter, r *http.Request, body []byte)
}

func newFake(t *testing.T, handler func(w http.ResponseWriter, r *http.Request, body []byte)) *fakePlatform {
	f := &fakePlatform{t: t, handler: handler}
	f.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.calls = append(f.calls, r.Method+" "+r.URL.Path)
		f.hosts = append(f.hosts, r.Host)
		f.mu.Unlock()
		f.handler(w, r, body)
	}))
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fakePlatform) client(store StateStore) *Client {
	return NewClient(Options{BaseOverride: f.srv.URL + "/", State: store})
}

func writeJSON(w http.ResponseWriter, body string) {
	w.Header().Set("Content-Type", "application/json")
	_, _ = io.WriteString(w, body)
}

func (f *fakePlatform) called(path string) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, c := range f.calls {
		if strings.HasSuffix(c, " "+path) {
			return true
		}
	}
	return false
}

const testBinding = "1:2:20:7"

// stateStore 预置一个与 testBinding 对应的 state。
func stateStore(state string) *memStore {
	s := newMemStore()
	s.data[state] = testBinding
	return s
}

func loginReq(source Source, cred Credentials, code, state string) LoginRequest {
	return LoginRequest{Source: source, Credentials: cred, Code: code, State: state, Binding: testBinding}
}

func requireQuery(t *testing.T, r *http.Request, want map[string]string) {
	t.Helper()
	for k, v := range want {
		if got := r.URL.Query().Get(k); got != v {
			t.Errorf("%s 的查询参数 %s = %q，期望 %q", r.URL.Path, k, got, v)
		}
	}
}

func TestDingTalkLogin(t *testing.T) {
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		switch r.URL.Path {
		case "/v1.0/oauth2/userAccessToken":
			if r.Method != http.MethodPost || r.Header.Get("Content-Type") != "application/json" {
				t.Errorf("请求方法或类型不对: %s %s", r.Method, r.Header.Get("Content-Type"))
			}
			if got := string(body); got != `{"clientId":"cid","clientSecret":"sec","code":"the-code","grantType":"authorization_code"}` {
				t.Errorf("请求体 = %s", got)
			}
			writeJSON(w, `{"accessToken":"AT","refreshToken":"RT","expireIn":7200,"corpId":"corp"}`)
		case "/v1.0/contact/users/me":
			if got := r.Header.Get("x-acs-dingtalk-access-token"); got != "AT" {
				t.Errorf("令牌头 = %q", got)
			}
			writeJSON(w, `{"openId":"oid","unionId":"uid","nick":"昵称","avatarUrl":"http://a/b.png","mobile":"1","code":"x"}`)
		default:
			w.WriteHeader(404)
		}
	})
	user, err := f.client(stateStore("st")).Login(context.Background(),
		loginReq(SourceDingTalkV2, Credentials{ClientID: "cid", ClientSecret: "sec"}, "the-code", "st"))
	if err != nil {
		t.Fatal(err)
	}
	if user.UUID != "uid" || deref(user.Nickname) != "昵称" || deref(user.Avatar) != "http://a/b.png" {
		t.Errorf("user = %+v", user)
	}
	for _, h := range f.hosts {
		if h != "api.dingtalk.com" {
			t.Errorf("Host = %s，应保留平台域名", h)
		}
	}
	wantToken := `{"accessToken":null,"expireIn":7200,"refreshToken":null,"refreshTokenExpireIn":0,"uid":null,"openId":"oid","accessCode":null,` +
		`"unionId":"uid","scope":null,"tokenType":null,"idToken":null,"macAlgorithm":null,"macKey":null,"code":null,"snapshotUser":false,` +
		`"oauthToken":null,"oauthTokenSecret":null,"userId":null,"screenName":null,"oauthCallbackConfirmed":null,"username":null,"corpId":"corp"}`
	if got := must(t)(user.Token.RawTokenJSON()); got != wantToken {
		t.Errorf("RawTokenJSON\n got  %s\n want %s", got, wantToken)
	}
	if deref(user.Token.AccessToken) != "AT" {
		t.Error("RawTokenJSON 不应修改原令牌")
	}
	if got := must(t)(RawUserInfoJSON(user.RawUserInfo)); got != `{"avatarUrl":"http://a/b.png","mobile":"1","nick":"昵称","openId":"oid","unionId":"uid"}` {
		t.Errorf("RawUserInfoJSON = %s", got)
	}
}

func TestDingTalkErrorsDoNotLeakPlatformText(t *testing.T) {
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		writeJSON(w, `{"code":"InvalidAuthenticationCode","message":"secret detail 1.2.3.4","requestid":"r"}`)
	})
	_, err := f.client(stateStore("st")).Login(context.Background(),
		loginReq(SourceDingTalkV2, Credentials{ClientID: "cid", ClientSecret: "sec"}, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台返回错误（错误码 InvalidAuthenticationCode） [DINGTALK_V2]")

	// 错误码含自由文本时省略
	f2 := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		writeJSON(w, `{"code":"bad code, hint: [x]"}`)
	})
	_, err = f2.client(stateStore("st")).Login(context.Background(),
		loginReq(SourceDingTalkV2, Credentials{ClientID: "cid", ClientSecret: "sec"}, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台返回错误 [DINGTALK_V2]")
}

func TestDingTalkMissingUserID(t *testing.T) {
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		if r.URL.Path == "/v1.0/oauth2/userAccessToken" {
			writeJSON(w, `{"accessToken":"AT"}`)
			return
		}
		writeJSON(w, `{"nick":"n"}`)
	})
	user, err := f.client(stateStore("st")).Login(context.Background(),
		loginReq(SourceDingTalkV2, Credentials{ClientID: "cid", ClientSecret: "sec"}, "c", "st"))
	if err != nil {
		t.Fatal(err)
	}
	// 由 service 报「未获取到用户标识」
	if user.UUID != "" {
		t.Errorf("UUID = %q", user.UUID)
	}
}

func TestWeComLogin(t *testing.T) {
	for _, withTicket := range []bool{false, true} {
		f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
			switch r.URL.Path {
			case "/cgi-bin/gettoken":
				requireQuery(t, r, map[string]string{"corpid": "ww id", "corpsecret": "sec&1"})
				if !strings.Contains(r.URL.RawQuery, "corpid=ww+id&corpsecret=sec%261") {
					t.Errorf("查询串未编码: %s", r.URL.RawQuery)
				}
				writeJSON(w, `{"errcode":0,"errmsg":"ok","access_token":"AT","expires_in":7200}`)
			case "/cgi-bin/user/getuserinfo":
				requireQuery(t, r, map[string]string{"access_token": "AT", "code": "c&d"})
				if withTicket {
					writeJSON(w, `{"errcode":0,"UserId":"zhang","user_ticket":"TICKET"}`)
				} else {
					writeJSON(w, `{"errcode":0,"UserId":"zhang"}`)
				}
			case "/cgi-bin/user/get":
				requireQuery(t, r, map[string]string{"access_token": "AT", "userid": "zhang"})
				writeJSON(w, `{"errcode":0,"userid":"zhang","alias":"张","avatar":"http://a/1"}`)
			case "/cgi-bin/auth/getuserdetail":
				requireQuery(t, r, map[string]string{"access_token": "AT"})
				if string(body) != `{"user_ticket":"TICKET"}` {
					t.Errorf("body = %s", body)
				}
				writeJSON(w, `{"errcode":0,"mobile":"13800000000","avatar":"http://a/2"}`)
			default:
				w.WriteHeader(404)
			}
		})
		cred := Credentials{ClientID: "ww id", ClientSecret: "sec&1", AgentID: "1000"}
		user, err := f.client(stateStore("st")).Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c&d", "st"))
		if err != nil {
			t.Fatal(err)
		}
		if user.UUID != "zhang" || deref(user.Nickname) != "张" {
			t.Errorf("user = %+v", user)
		}
		if deref(user.Token.Code) != "c&d" || user.Token.ExpireIn != 7200 {
			t.Errorf("token = %+v", user.Token)
		}
		for _, h := range f.hosts {
			if h != "qyapi.weixin.qq.com" {
				t.Errorf("Host = %s", h)
			}
		}
		if withTicket != f.called("/cgi-bin/auth/getuserdetail") {
			t.Errorf("withTicket=%v 但 getuserdetail 调用=%v", withTicket, f.called("/cgi-bin/auth/getuserdetail"))
		}
		wantAvatar := "http://a/1"
		if withTicket {
			wantAvatar = "http://a/2" // 敏感信息覆盖同名键
		}
		// 头像在合并敏感信息之后取（同 Rust），与原始数据一致
		if deref(user.Avatar) != wantAvatar || user.RawUserInfo.(map[string]any)["avatar"] != wantAvatar {
			t.Errorf("avatar=%v raw=%v", deref(user.Avatar), user.RawUserInfo)
		}
	}
}

func TestWeComErrors(t *testing.T) {
	cred := Credentials{ClientID: "ww", ClientSecret: "sec", AgentID: "1"}
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		writeJSON(w, `{"errcode":40001,"errmsg":"invalid credential, hint: [abc], from ip: 1.2.3.4"}`)
	})
	_, err := f.client(stateStore("st")).Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台返回错误（错误码 40001） [WECHAT_ENTERPRISE]")

	// 没有 UserId（如非企业成员）
	f = newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		if r.URL.Path == "/cgi-bin/gettoken" {
			writeJSON(w, `{"errcode":0,"access_token":"AT"}`)
			return
		}
		writeJSON(w, `{"errcode":0,"OpenId":"o","DeviceId":"d"}`)
	})
	_, err = f.client(stateStore("st")).Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c", "st"))
	assertAuthError(t, err, StatusUnidentifiedPlatform, "Unidentified platform [WECHAT_ENTERPRISE]")
	if f.called("/cgi-bin/user/get") {
		t.Error("没有 UserId 时不应继续请求")
	}
}

func TestWeChatMpLogin(t *testing.T) {
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		switch r.URL.Path {
		case "/sns/oauth2/access_token":
			requireQuery(t, r, map[string]string{"appid": "wx1", "secret": "sec", "code": "c", "grant_type": "authorization_code"})
			writeJSON(w, `{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_userinfo","is_snapshotuser":1}`)
		case "/sns/userinfo":
			requireQuery(t, r, map[string]string{"access_token": "AT", "openid": "OID", "lang": "zh_CN"})
			writeJSON(w, `{"openid":"OID","nickname":"昵","headimgurl":"http://h","unionid":"UNION"}`)
		}
	})
	user, err := f.client(stateStore("st")).Login(context.Background(),
		loginReq(SourceWeChatMp, Credentials{ClientID: "wx1", ClientSecret: "sec"}, "c", "st"))
	if err != nil {
		t.Fatal(err)
	}
	if user.UUID != "OID" || deref(user.Nickname) != "昵" || deref(user.Avatar) != "http://h" || deref(user.Token.UnionID) != "UNION" || !user.Token.SnapshotUser {
		t.Errorf("user = %+v", user)
	}
	for _, h := range f.hosts {
		if h != "api.weixin.qq.com" {
			t.Errorf("Host = %s", h)
		}
	}
}

func TestWeChatMpSnsapiBaseSkipsUserInfo(t *testing.T) {
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		if r.URL.Path != "/sns/oauth2/access_token" {
			t.Errorf("不应请求 %s", r.URL.Path)
		}
		writeJSON(w, `{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_base"}`)
	})
	user, err := f.client(stateStore("st")).Login(context.Background(),
		loginReq(SourceWeChatMp, Credentials{ClientID: "wx1", ClientSecret: "sec"}, "c", "st"))
	if err != nil {
		t.Fatal(err)
	}
	if user.UUID != "OID" || user.Nickname != nil || user.Avatar != nil {
		t.Errorf("user = %+v", user)
	}
	raw := user.RawUserInfo.(map[string]any)
	if _, ok := raw["uid"]; ok {
		t.Error("原始数据不输出 null")
	}
	if raw["accessToken"] != "AT" {
		t.Errorf("raw = %v", raw)
	}
	// 保存前脱敏：令牌本身不入库，键按字典序
	if got := must(t)(RawUserInfoJSON(user.RawUserInfo)); got != `{"expireIn":7200,"openId":"OID","refreshTokenExpireIn":0,"scope":"snsapi_base","snapshotUser":false}` {
		t.Errorf("RawUserInfoJSON = %s", got)
	}
}

func TestWeChatMpErrcodeAlwaysFails(t *testing.T) {
	for _, body := range []string{
		`{"errcode":40029,"errmsg":"invalid code, rid: 6123"}`,
		`{"errcode":0,"errmsg":"ok"}`,
	} {
		f := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) { writeJSON(w, body) })
		_, err := f.client(stateStore("st")).Login(context.Background(),
			loginReq(SourceWeChatMp, Credentials{ClientID: "wx1", ClientSecret: "sec"}, "c", "st"))
		if body[11] == '4' {
			assertAuthError(t, err, 40029, "社交平台返回错误（错误码 40029）")
		} else {
			assertAuthError(t, err, 0, "社交平台返回错误（错误码 0）")
		}
	}
}

func TestWeChatMiniProgramLoginIgnoresState(t *testing.T) {
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		if r.URL.Path != "/sns/jscode2session" {
			t.Errorf("path = %s", r.URL.Path)
		}
		requireQuery(t, r, map[string]string{"appid": "wxm", "secret": "sec", "js_code": "c", "grant_type": "authorization_code"})
		writeJSON(w, `{"openid":"OID","session_key":"SK","unionid":"UN"}`)
	})
	// 无 state、无存储也通过
	user, err := f.client(nil).Login(context.Background(),
		LoginRequest{Source: SourceWeChatMiniProgram, Credentials: Credentials{ClientID: "wxm", ClientSecret: "sec"}, Code: "c"})
	if err != nil {
		t.Fatal(err)
	}
	if user.UUID != "OID" || deref(user.Nickname) != "" || user.Nickname == nil || user.Avatar == nil || user.RawUserInfo != nil {
		t.Errorf("user = %+v", user)
	}
	if deref(user.Token.AccessToken) != "SK" || deref(user.Token.UnionID) != "UN" {
		t.Errorf("token = %+v", user.Token)
	}
	if got := must(t)(user.Token.RawTokenJSON()); strings.Contains(got, "SK") || !strings.Contains(got, `"accessToken":null`) || !strings.Contains(got, `"openId":"OID"`) {
		t.Errorf("RawTokenJSON = %s", got)
	}
	if got := must(t)(RawUserInfoJSON(user.RawUserInfo)); got != "null" {
		t.Errorf("RawUserInfoJSON = %s", got)
	}

	f2 := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		writeJSON(w, `{"errcode":40029,"errmsg":"invalid code"}`)
	})
	_, err = f2.client(nil).Login(context.Background(),
		LoginRequest{Source: SourceWeChatMiniProgram, Credentials: Credentials{ClientID: "wxm", ClientSecret: "sec"}, Code: "c"})
	assertAuthError(t, err, 40029, "社交平台返回错误（错误码 40029）")
}

func TestLoginPreChecks(t *testing.T) {
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {
		t.Errorf("不应请求平台: %s", r.URL.Path)
	})
	cred := Credentials{ClientID: "cid", ClientSecret: "sec"}
	ctx := context.Background()

	store := stateStore("st")
	client := f.client(store)
	_, err := client.Login(ctx, loginReq(SourceDingTalkV2, cred, "", "st"))
	assertAuthError(t, err, StatusIllegalCode, "Illegal code [DINGTALK_V2]")
	_, err = client.Login(ctx, loginReq(SourceDingTalkV2, cred, "c", ""))
	assertAuthError(t, err, StatusIllegalState, "Illegal state [DINGTALK_V2]")
	_, err = client.Login(ctx, loginReq(SourceDingTalkV2, cred, "c", "other"))
	assertAuthError(t, err, StatusIllegalState, "Illegal state [DINGTALK_V2]")
	// 上下文不符不消耗 state
	bad := loginReq(SourceDingTalkV2, cred, "c", "st")
	bad.Binding = "9:2:20:7"
	_, err = client.Login(ctx, bad)
	assertAuthError(t, err, StatusIllegalState, "Illegal state [DINGTALK_V2]")
	if _, ok := store.data["st"]; !ok {
		t.Error("上下文不符的请求不应消耗 state")
	}
	// 超长 state 不查缓存：即使缓存里恰有该键也判非法且不消耗；恰好上限的仍正常消费
	long, edge := strings.Repeat("s", maxStateBytes+1), strings.Repeat("s", maxStateBytes)
	store.data[long], store.data[edge] = testBinding, testBinding
	_, err = client.Login(ctx, loginReq(SourceDingTalkV2, cred, "c", long))
	assertAuthError(t, err, StatusIllegalState, "Illegal state [DINGTALK_V2]")
	if _, ok := store.data[long]; !ok {
		t.Error("超长 state 不应查询或消耗缓存")
	}
	edgeReq := loginReq(SourceGitee, cred, "c", edge)
	edgeReq.RedirectURI = "https://x/cb"
	_, err = client.Login(ctx, edgeReq)
	assertAuthError(t, err, StatusFailure, "暂不支持该平台的授权码登录 [GITEE]")
	if _, ok := store.data[edge]; ok {
		t.Error("恰好上限的 state 应正常校验并消费")
	}
	delete(store.data, long)

	// 没有回调地址的平台：Illegal redirect uri
	for source, name := range map[Source]string{SourceGitee: "GITEE", SourceWeChatOpen: "WECHAT_OPEN", SourceQQ: "QQ", SourceWeibo: "WEIBO"} {
		_, err = client.Login(ctx, loginReq(source, cred, "c", "st"))
		assertAuthError(t, err, StatusIllegalRedirectURI, "Illegal redirect uri ["+name+"]")
	}
	// 凭据不全
	_, err = client.Login(ctx, loginReq(SourceDingTalkV2, Credentials{ClientID: "x"}, "c", "st"))
	assertAuthError(t, err, StatusParameterIncomplete, "Parameter incomplete [DINGTALK_V2]")
	// 支付宝：忽略回调地址与 state，仍不支持
	_, err = client.Login(ctx, loginReq(SourceAlipay, cred, "c", ""))
	assertAuthError(t, err, StatusFailure, "暂不支持该平台的授权码登录 [ALIPAY]")
	// 回调地址合法时 Gitee 也只能生成授权地址
	withURI := loginReq(SourceGitee, cred, "c", "st")
	withURI.RedirectURI = "https://x/cb"
	_, err = client.Login(ctx, withURI)
	assertAuthError(t, err, StatusFailure, "暂不支持该平台的授权码登录 [GITEE]")
	if _, ok := store.data["st"]; ok {
		t.Error("state 校验通过后应被消费")
	}
	// 一个 state 只能用一次
	_, err = client.Login(ctx, loginReq(SourceDingTalkV2, cred, "c", "st"))
	assertAuthError(t, err, StatusIllegalState, "Illegal state [DINGTALK_V2]")
}

func TestLoginWithoutStateStoreFails(t *testing.T) {
	client := NewClient(Options{})
	_, err := client.Login(context.Background(), loginReq(SourceDingTalkV2, Credentials{ClientID: "a", ClientSecret: "b"}, "c", "st"))
	if err == nil || strings.Contains(err.Error(), "Illegal") {
		t.Errorf("err = %v，应是系统错误而不是授权失败", err)
	}
}

func TestNetworkFailureAndNonJSON(t *testing.T) {
	cred := Credentials{ClientID: "ww", ClientSecret: "TOPSECRET", AgentID: "1"}
	var logs bytes.Buffer
	old := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&logs, nil)))
	t.Cleanup(func() { slog.SetDefault(old) })

	// 网络错误：服务已关闭
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, body []byte) {})
	client := f.client(stateStore("st"))
	f.srv.Close()
	_, err := client.Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "CODE123", "st"))
	assertAuthError(t, err, StatusFailure, "请求社交平台失败 [WECHAT_ENTERPRISE]")
	if logs.Len() == 0 {
		t.Error("网络错误详情应写运行日志")
	}
	for _, leak := range []string{"TOPSECRET", "CODE123", "corpsecret", "127.0.0.1:"} {
		if strings.Contains(logs.String(), leak) {
			t.Errorf("运行日志泄漏了 %q: %s", leak, logs.String())
		}
	}

	// 非 JSON、非对象、尾部多余内容
	for _, body := range []string{"<html>nope TOPSECRET</html>", `[1]`, `"x"`, ``, `{"a":1} x`} {
		f := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) { _, _ = io.WriteString(w, body) })
		_, err = f.client(stateStore("st")).Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c", "st"))
		assertAuthError(t, err, StatusFailure, "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]")
	}
	if strings.Contains(logs.String(), "nope") {
		t.Error("运行日志不应记录响应原文")
	}
}

func TestRedirectsAreNotFollowed(t *testing.T) {
	target := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) { writeJSON(w, `{"errcode":0}`) })
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) {
		http.Redirect(w, r, target.srv.URL+"/evil", http.StatusFound)
	})
	_, err := f.client(stateStore("st")).Login(context.Background(),
		loginReq(SourceWeChatEnterprise, Credentials{ClientID: "ww", ClientSecret: "s", AgentID: "1"}, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]")
	if len(target.calls) != 0 {
		t.Error("不应跟随重定向")
	}
}

// TestRedirectHardening 无法解析的 Location：http.Client 在 CheckRedirect 之前解析它，错误里带原文；Location 在传输层
// 去掉后按普通 3xx 响应处理（非 JSON 失败），运行日志不出现 Location 原文。调用方自带、会跟随重定向的客户端同样不跟随。
func TestRedirectHardening(t *testing.T) {
	var logs bytes.Buffer
	old := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&logs, nil)))
	t.Cleanup(func() { slog.SetDefault(old) })
	cred := Credentials{ClientID: "ww", ClientSecret: "s", AgentID: "1"}

	f := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) {
		w.Header()["Location"] = []string{"http://[::1%zz-LEAKED-LOCATION/"}
		w.WriteHeader(http.StatusFound)
	})
	_, err := f.client(stateStore("st")).Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]")
	if strings.Contains(logs.String(), "LEAKED") || !strings.Contains(logs.String(), "status=302") {
		t.Errorf("运行日志：%s", logs.String())
	}

	target := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) { writeJSON(w, `{"errcode":0}`) })
	redirect := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) {
		http.Redirect(w, r, target.srv.URL+"/evil", http.StatusTemporaryRedirect)
	})
	following := &http.Client{} // 默认会跟随重定向
	client := NewClient(Options{HTTP: following, BaseOverride: redirect.srv.URL, State: stateStore("st")})
	_, err = client.Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]")
	if len(target.calls) != 0 || following.CheckRedirect != nil {
		t.Error("自带的客户端也不应跟随重定向，且不改动调用方的客户端")
	}
}

// TestNonSuccessStatusAndLargeBody 与 JustAuth 一样不看状态码：非 2xx 的 JSON 按平台错误码处理；响应体超过 8 MiB
// 为固定的「社交平台响应过大」，不按截断后的内容解析。
func TestNonSuccessStatusAndLargeBody(t *testing.T) {
	cred := Credentials{ClientID: "ww", ClientSecret: "s", AgentID: "1"}
	f := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusInternalServerError)
		_, _ = io.WriteString(w, `{"errcode":40029,"errmsg":"invalid code, hint: [x] from ip: 1.2.3.4"}`)
	})
	_, err := f.client(stateStore("st")).Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台返回错误（错误码 40029） [WECHAT_ENTERPRISE]")

	big := newFake(t, func(w http.ResponseWriter, r *http.Request, _ []byte) {
		_, _ = io.WriteString(w, `{"errcode":0,"pad":"`+strings.Repeat("x", maxResponseBytes)+`"}`)
	})
	_, err = big.client(stateStore("st")).Login(context.Background(), loginReq(SourceWeChatEnterprise, cred, "c", "st"))
	assertAuthError(t, err, StatusFailure, "社交平台响应过大 [WECHAT_ENTERPRISE]")
}

func TestGetters(t *testing.T) {
	var object map[string]any
	dec := json.NewDecoder(strings.NewReader(`{"a":1,"b":"2","c":3.9,"d":null,"e":true,"f":"x","g":{"k":"<v>"},"h":99999999999}`))
	dec.UseNumber()
	if err := dec.Decode(&object); err != nil {
		t.Fatal(err)
	}
	if deref(getString(object, "a")) != "1" || getString(object, "d") != nil || getString(object, "missing") != nil ||
		deref(getString(object, "e")) != "true" || deref(getString(object, "g")) != `{"k":"<v>"}` {
		t.Error("getString")
	}
	if getInt(object, "b") != 2 || getInt(object, "c") != 3 || getInt(object, "missing") != 0 || getInt(object, "f") != 0 || getInt(object, "a") != 1 {
		t.Error("getInt")
	}
	// Rust 的 as i32 截断
	big := int64(99999999999)
	if got := getInt(object, "h"); got != int32(big) {
		t.Errorf("getInt 溢出 = %d", got)
	}
}

func TestPlatformError(t *testing.T) {
	cases := map[string]string{
		"40029":                      "社交平台返回错误（错误码 40029）",
		"Forbidden.AccessDenied_x-1": "社交平台返回错误（错误码 Forbidden.AccessDenied_x-1）",
		"invalid code, hint: [abc]":  "社交平台返回错误",
		"错误":                         "社交平台返回错误",
		strings.Repeat("a", 65):      "社交平台返回错误",
		"":                           "社交平台返回错误",
		strings.Repeat("a", 64):      "社交平台返回错误（错误码 " + strings.Repeat("a", 64) + "）",
	}
	for in, want := range cases {
		if got := platformError(&in); got != want {
			t.Errorf("%q: %s", in, got)
		}
	}
	if platformError(nil) != "社交平台返回错误" {
		t.Error("nil")
	}
}
