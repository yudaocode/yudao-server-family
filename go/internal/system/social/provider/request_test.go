package provider

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/url"
	"strings"
	"testing"
)

func TestNewRequestErrors(t *testing.T) {
	c := NewClient(Options{State: newMemStore()})
	good := Credentials{ClientID: "id", ClientSecret: "s", AgentID: "1", PublicKey: "k"}
	redirect := "https://example.com/cb"
	cases := []struct {
		name       string
		socialType int32
		cred       Credentials
		redirect   *string
		code       int
		msg        string
	}{
		{"未知平台", 99, good, &redirect, StatusFailure, "社交平台未开启"},
		{"密钥为空白", SocialTypeDingTalk, Credentials{ClientID: "id", ClientSecret: " "}, nil, StatusFailure, "社交平台未配置"},
		{"企业微信缺 agentId", SocialTypeWeChatEnterprise, Credentials{ClientID: "id", ClientSecret: "s"}, nil, StatusFailure, "社交平台未配置"},
		{"支付宝缺公钥", SocialTypeAlipayMini, Credentials{ClientID: "id", ClientSecret: "s"}, nil, StatusFailure, "社交平台未配置"},
		{"支付宝不支持", SocialTypeAlipayMini, good, nil, StatusFailure, "暂不支持支付宝小程序授权"},
		{"Gitee 无回调地址", SocialTypeGitee, good, nil, StatusIllegalRedirectURI, "Illegal redirect uri [GITEE]"},
		{"QQ 回调地址非 http", SocialTypeQQ, good, ptr("ftp://x"), StatusIllegalRedirectURI, "Illegal redirect uri [QQ]"},
	}
	for _, tc := range cases {
		_, err := c.NewRequest(tc.socialType, tc.cred, tc.redirect)
		if err == nil {
			t.Errorf("%s: 期望失败", tc.name)
			continue
		}
		assertAuthError(t, err, tc.code, tc.msg)
	}
	// 钉钉等忽略回调地址
	for _, st := range []int32{SocialTypeDingTalk, SocialTypeWeChatEnterprise, SocialTypeWeChatMp, SocialTypeWeChatMini} {
		if _, err := c.NewRequest(st, good, nil); err != nil {
			t.Errorf("类型 %d: %v", st, err)
		}
	}
}

func TestRequestAuthorizeAndLogin(t *testing.T) {
	store := newMemStore()
	c := NewClient(Options{State: store})
	req, err := c.NewRequest(SocialTypeGitee, Credentials{ClientID: "id", ClientSecret: "s"}, ptr("https://example.com/cb"))
	if err != nil {
		t.Fatal(err)
	}
	got, err := req.AuthorizeURL(context.Background(), "st1", testBinding)
	if err != nil {
		t.Fatal(err)
	}
	if want := "https://gitee.com/oauth/authorize?response_type=code&client_id=id&redirect_uri=https://example.com/cb&state=st1&scope=user_info"; got != want {
		t.Errorf("got %s", got)
	}
	if store.data["st1"] != testBinding {
		t.Error("state 未写入")
	}
	// Gitee 带回调地址时仍不支持授权码登录
	_, err = req.Login(context.Background(), "code", "st1", testBinding)
	assertAuthError(t, err, StatusFailure, "暂不支持该平台的授权码登录 [GITEE]")

	mini, err := c.NewRequest(SocialTypeWeChatMini, Credentials{ClientID: "id", ClientSecret: "s"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := mini.AuthorizeURL(context.Background(), "st2", testBinding); !errors.Is(err, ErrAuthorizeUnsupported) {
		t.Errorf("err = %v", err)
	}
	if _, ok := store.data["st2"]; ok {
		t.Error("小程序不应写 state")
	}
}

func TestJustAuthEncodeUsesPercent20(t *testing.T) {
	for in, want := range map[string]string{
		"a b+c": "a%20b%2Bc", "https://x/?a=1&b=中": "https%3A%2F%2Fx%2F%3Fa%3D1%26b%3D%E4%B8%AD", "": "", "*-._~": "*-._%7E",
	} {
		if got := justAuthEncode(in); got != want {
			t.Errorf("justAuthEncode(%q) = %q，期望 %q", in, got, want)
		}
	}
	// 服务端请求的查询串仍是 +（同 Rust form_urlencoded）
	if got := query("/p", [][2]string{{"code", "a b&c"}, {"k", "中"}}); got != "/p?code=a+b%26c&k=%E4%B8%AD" {
		t.Errorf("query = %s", got)
	}
}

func TestDescribeStripsAddresses(t *testing.T) {
	op := &net.OpError{Op: "dial", Net: "tcp", Addr: &net.TCPAddr{IP: net.IPv4(10, 1, 2, 3), Port: 8443},
		Err: errors.New("connect: connection refused")}
	wrapped := &url.Error{Op: "Get", URL: "https://h/p?secret=TOPSECRET", Err: op}
	got := describe(fmt.Errorf("wrap: %w", wrapped))
	for _, leak := range []string{"10.1.2.3", "8443", "TOPSECRET", "https://"} {
		if strings.Contains(got, leak) {
			t.Errorf("describe 泄漏了 %q: %s", leak, got)
		}
	}
	if got != "dial tcp: connect: connection refused" {
		t.Errorf("describe = %q", got)
	}
	// 读取阶段的 OpError（带本端与远端地址）
	read := &url.Error{Op: "Post", URL: "https://h/?code=C", Err: &net.OpError{Op: "read", Net: "tcp",
		Source: &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1), Port: 1111}, Addr: &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1), Port: 2222},
		Err: errors.New("connection reset by peer")}}
	if got := describe(read); got != "read tcp: connection reset by peer" {
		t.Errorf("describe = %q", got)
	}
	if got := describe(errors.New("plain")); got != "plain" {
		t.Errorf("describe = %q", got)
	}
}

// 带 Redis 的端到端：生成授权地址写 state，再登录消费。只连 YUDAO_TEST_REDIS_URL。
func TestRequestWithRedisState(t *testing.T) {
	rdb := testRedis(t)
	ctx := context.Background()
	const state = "provider-test-state-3"
	t.Cleanup(func() { rdb.Del(ctx, StateKeyPrefix+state) })
	c := NewClient(Options{Redis: rdb})
	req, err := c.NewRequest(SocialTypeGitee, Credentials{ClientID: "id", ClientSecret: "s"}, ptr("https://example.com/cb"))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := req.AuthorizeURL(ctx, state, testBinding); err != nil {
		t.Fatal(err)
	}
	if v, _ := rdb.Get(ctx, StateKeyPrefix+state).Result(); v != testBinding {
		t.Errorf("state 值 = %q", v)
	}
	// 钉钉请求用同一个 state 但绑定不符：Illegal state 且不消耗
	other, _ := c.NewRequest(SocialTypeDingTalk, Credentials{ClientID: "id", ClientSecret: "s"}, nil)
	_, err = other.Login(ctx, "code", state, "9:9:9:9")
	assertAuthError(t, err, StatusIllegalState, "Illegal state [DINGTALK_V2]")
	if rdb.Exists(ctx, StateKeyPrefix+state).Val() != 1 {
		t.Error("不符的请求不应消耗 state")
	}
}
