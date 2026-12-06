package provider

import (
	"bufio"
	"context"
	"errors"
	"os"
	"strings"
	"sync"
	"testing"
)

// 内存版 state 存储，语义同 RedisStateStore：值一致才删除并通过，不一致不消耗。
type memStore struct {
	mu   sync.Mutex
	data map[string]string
}

func newMemStore() *memStore { return &memStore{data: map[string]string{}} }

func (m *memStore) Save(_ context.Context, state, binding string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.data[state] = binding
	return nil
}

func (m *memStore) Consume(_ context.Context, state, binding string) (bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if v, ok := m.data[state]; ok && v == binding {
		delete(m.data, state)
		return true, nil
	}
	return false, nil
}

var probeSources = map[string]Source{
	"GITEE": SourceGitee, "DINGTALK": SourceDingTalkV2, "WECHAT_ENTERPRISE": SourceWeChatEnterprise,
	"WECHAT_MP": SourceWeChatMp, "WECHAT_OPEN": SourceWeChatOpen, "QQ": SourceQQ, "WEIBO": SourceWeibo,
}

// testdata/authorize-probe.txt 由 JustAuth 1.16.7 实际生成：output/go/social-probe/AuthorizeProbe.java
// （classpath 取自固定 Java 基线的 yudao-server.jar：JustAuth-1.16.7、simple-http-1.0.5、fastjson 2.0.66；AuthConfig
// 用 new + setter，保留 lang 默认值 "zh"，与 Spring 绑定 yaml 一致），每行 case|client_id|agent_id|redirect_uri|state|
// authorize_url。第 4 组输入含 `*`、`~`（公众号 redirect_uri 的 `*` 为 %2A）。
// JustAuth 不编码 client_id、agentid，Go（同 Rust）编码，所以含特殊字符的用例把期望里的原文替换为编码值；
// 其它部分逐字符一致。
func TestAuthorizeURLMatchesJustAuthProbe(t *testing.T) {
	f, err := os.Open("testdata/authorize-probe.txt")
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	seen := map[string]int{}
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		fields := strings.Split(scanner.Text(), "|")
		if len(fields) != 6 {
			t.Fatalf("探针行格式不对: %q", scanner.Text())
		}
		name, clientID, agentID, redirect, state, want := fields[0], fields[1], fields[2], fields[3], fields[4], fields[5]
		source := probeSources[name]
		seen[name]++
		want = strings.Replace(want, "client_id="+clientID, "client_id="+formEncode(clientID), 1)
		want = strings.Replace(want, "appid="+clientID, "appid="+formEncode(clientID), 1)
		want = strings.Replace(want, "agentid="+agentID, "agentid="+formEncode(agentID), 1)

		store := newMemStore()
		client := NewClient(Options{State: store})
		got, err := client.AuthorizeURL(context.Background(), AuthorizeRequest{
			Source:      source,
			Credentials: Credentials{ClientID: clientID, ClientSecret: "secret", AgentID: agentID},
			RedirectURI: redirect, State: state, Binding: "1:1:" + name,
		})
		if err != nil {
			t.Fatalf("%s(%s): %v", name, redirect, err)
		}
		if got != want {
			t.Errorf("%s(%s)\n got  %s\n want %s", name, redirect, got, want)
		}
		if store.data[state] != "1:1:"+name {
			t.Errorf("%s: state 未写入缓存", name)
		}
	}
	if len(seen) != 7 {
		t.Fatalf("探针覆盖的平台数 = %d", len(seen))
	}
	for name, n := range seen {
		if n != 4 {
			t.Errorf("%s 用例数 = %d", name, n)
		}
	}
}

func TestAuthorizeURLUnsupportedAndInvalid(t *testing.T) {
	store := newMemStore()
	client := NewClient(Options{State: store})
	cred := Credentials{ClientID: "id", ClientSecret: "s", AgentID: "1", PublicKey: "k"}
	for _, source := range []Source{SourceWeChatMiniProgram, SourceAlipay} {
		_, err := client.AuthorizeURL(context.Background(), AuthorizeRequest{Source: source, Credentials: cred, State: "st"})
		if !errors.Is(err, ErrAuthorizeUnsupported) {
			t.Errorf("%s: err = %v", source.Name(), err)
		}
	}
	if len(store.data) != 0 {
		t.Error("不支持授权地址的平台不应写 state")
	}
	// Gitee 的回调地址必须是 http(s) 开头
	_, err := client.AuthorizeURL(context.Background(), AuthorizeRequest{Source: SourceGitee, Credentials: cred, RedirectURI: "ftp://x", State: "st"})
	assertAuthError(t, err, StatusIllegalRedirectURI, "Illegal redirect uri [GITEE]")
	// 钉钉缺密钥
	_, err = client.AuthorizeURL(context.Background(), AuthorizeRequest{Source: SourceDingTalkV2, Credentials: Credentials{ClientID: "id"}, State: "st"})
	assertAuthError(t, err, StatusParameterIncomplete, "Parameter incomplete [DINGTALK_V2]")
	// 企业微信缺 agentId
	_, err = client.AuthorizeURL(context.Background(), AuthorizeRequest{Source: SourceWeChatEnterprise, Credentials: Credentials{ClientID: "id", ClientSecret: "s"}, State: "st"})
	assertAuthError(t, err, StatusParameterIncomplete, "Parameter incomplete [WECHAT_ENTERPRISE]")
	if len(store.data) != 0 {
		t.Error("失败时不应写 state")
	}
}

func TestCheckRedirectURIPrefixes(t *testing.T) {
	cred := Credentials{ClientID: "id", ClientSecret: "s"}
	for _, uri := range []string{"http://x", "https://x", "http%3A%2F%2Fx", "https%3A%2F%2Fx"} {
		if err := Check(SourceGitee, cred, uri); err != nil {
			t.Errorf("%s: %v", uri, err)
		}
	}
	for _, uri := range []string{"", "ftp://x", "HTTP://x"} {
		assertAuthError(t, Check(SourceGitee, cred, uri), StatusIllegalRedirectURI, "Illegal redirect uri [GITEE]")
	}
	// 钉钉、企业微信、公众号、小程序、支付宝忽略回调地址
	for _, source := range []Source{SourceDingTalkV2, SourceWeChatMp, SourceWeChatMiniProgram, SourceAlipay} {
		if err := Check(source, cred, ""); err != nil {
			t.Errorf("%s: %v", source.Name(), err)
		}
	}
}

func TestSocialTypeMapping(t *testing.T) {
	names := map[int32]string{
		10: "GITEE", 20: "DINGTALK_V2", 30: "WECHAT_ENTERPRISE", 31: "WECHAT_MP", 32: "WECHAT_OPEN",
		34: "WECHAT_MINI_PROGRAM", 40: "ALIPAY", 50: "QQ", 60: "WEIBO",
	}
	if len(AllSocialTypes) != len(names) {
		t.Fatal("AllSocialTypes 数量不对")
	}
	for _, st := range AllSocialTypes {
		source, ok := SourceOf(st)
		if !ok || source.Name() != names[st] || source.SocialType() != st {
			t.Errorf("%d: %v %v", st, source.Name(), ok)
		}
	}
	if _, ok := SourceOf(99); ok {
		t.Error("未知类型不应识别")
	}
}

func TestCredentialsComplete(t *testing.T) {
	cases := []struct {
		source Source
		cred   Credentials
		want   bool
	}{
		{SourceGitee, Credentials{ClientID: "a", ClientSecret: "b"}, true},
		{SourceGitee, Credentials{ClientID: " ", ClientSecret: "b"}, false},
		{SourceWeChatEnterprise, Credentials{ClientID: "a", ClientSecret: "b"}, false},
		{SourceWeChatEnterprise, Credentials{ClientID: "a", ClientSecret: "b", AgentID: "1"}, true},
		{SourceAlipay, Credentials{ClientID: "a", ClientSecret: "b"}, false},
		{SourceAlipay, Credentials{ClientID: "a", ClientSecret: "b", PublicKey: "k"}, true},
	}
	for i, c := range cases {
		if got := c.cred.Complete(c.source); got != c.want {
			t.Errorf("case %d: %v", i, got)
		}
	}
}

func TestFormEncode(t *testing.T) {
	if got := formEncode("a b&c/中*~-._"); got != "a+b%26c%2F%E4%B8%AD*%7E-._" {
		t.Errorf("formEncode = %s", got)
	}
	if got := query("/p", [][2]string{{"code", "a b&c"}, {"k", "中"}}); got != "/p?code=a+b%26c&k=%E4%B8%AD" {
		t.Errorf("query = %s", got)
	}
	if got := buildURL("https://a/b", [][2]string{{"x", "1"}, {"y", ""}}); got != "https://a/b?x=1&y=" {
		t.Errorf("buildURL = %s", got)
	}
	if got := buildURL("https://a/b?x=1", [][2]string{{"scope", "all"}}); got != "https://a/b?x=1&scope=all" {
		t.Errorf("buildURL = %s", got)
	}
}

func assertAuthError(t *testing.T, err error, code int, msg string) {
	t.Helper()
	var authErr *AuthError
	if !errors.As(err, &authErr) {
		t.Fatalf("err = %v，期望 *AuthError", err)
	}
	if authErr.Code != code || authErr.Msg != msg {
		t.Fatalf("AuthError = {%d %q}，期望 {%d %q}", authErr.Code, authErr.Msg, code, msg)
	}
}
