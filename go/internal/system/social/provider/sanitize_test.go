package provider

import (
	"strings"
	"testing"
)

func TestRawUserInfoRemovesCredentialsRecursively(t *testing.T) {
	value, err := unmarshal([]byte(`{"accessToken":"a","refresh_token":"r","openId":"o","expireIn":7200,` +
		`"nested":[{"session_key":"s","nick":"n"}],"code":"c","corpId":"x","User_Ticket":"t","Secret":"z","mac_key":"m","idToken":"i"}`))
	if err != nil {
		t.Fatal(err)
	}
	got := must(t)(RawUserInfoJSON(value))
	want := `{"corpId":"x","expireIn":7200,"nested":[{"nick":"n"}],"openId":"o"}`
	if got != want {
		t.Errorf("got %s\nwant %s", got, want)
	}
	// 入参不被修改
	if _, ok := value.(map[string]any)["accessToken"]; !ok {
		t.Error("RawUserInfoJSON 不应修改入参")
	}
	if must(t)(RawUserInfoJSON(nil)) != "null" {
		t.Error("nil 应为 null")
	}
}

func TestRawUserInfoKeepsNumbersAndNoHTMLEscape(t *testing.T) {
	value, _ := unmarshal([]byte(`{"b":1.50,"a":"<x>&","big":12345678901234567890}`))
	if got := must(t)(RawUserInfoJSON(value)); got != `{"a":"<x>&","b":1.50,"big":12345678901234567890}` {
		t.Errorf("got %s", got)
	}
}

func TestOversizedJSONIsReplaced(t *testing.T) {
	value := map[string]any{"nick": strings.Repeat("x", 2000)}
	if got := must(t)(RawUserInfoJSON(value)); got != `{"truncated":true}` {
		t.Errorf("got %s", got)
	}
	// 恰好 1024 个字符保留：{"k":"…"} 共 8 个固定字符
	exact := map[string]any{"k": strings.Repeat("中", RawInfoMaxChars-8)}
	if got := must(t)(RawUserInfoJSON(exact)); strings.Contains(got, "truncated") {
		t.Error("1024 字符应保留")
	}
	over := map[string]any{"k": strings.Repeat("中", RawInfoMaxChars-7)}
	if got := must(t)(RawUserInfoJSON(over)); got != `{"truncated":true}` {
		t.Error("1025 字符应替换")
	}
	if FitColumn("ab") != "ab" {
		t.Error("FitColumn")
	}
}

func TestScrubJSON(t *testing.T) {
	if got, ok := ScrubJSON(`{"accessToken":"a","unionId":"u"}`); !ok || got != `{"unionId":"u"}` {
		t.Errorf("got %s %v", got, ok)
	}
	if got, ok := ScrubJSON("null"); !ok || got != "null" {
		t.Errorf("got %s %v", got, ok)
	}
	for _, bad := range []string{`{"accessToken":"a",`, ``, `{} x`} {
		if _, ok := ScrubJSON(bad); ok {
			t.Errorf("%q 不应合法", bad)
		}
	}
}

func TestRawTokenJSONNullsCredentials(t *testing.T) {
	s := func(v string) *string { return &v }
	token := AuthToken{
		AccessToken: s("a"), RefreshToken: s("r"), IDToken: s("i"), AccessCode: s("ac"), Code: s("c"),
		OauthToken: s("o"), OauthTokenSecret: s("os"), MacKey: s("mk"), OpenID: s("oid"), Scope: s("sc"), ExpireIn: 5,
	}
	got := must(t)(token.RawTokenJSON())
	for _, leak := range []string{`"a"`, `"r"`, `"i"`, `"ac"`, `"c"`, `"o"`, `"os"`, `"mk"`} {
		if strings.Contains(got, leak) {
			t.Errorf("令牌 JSON 含 %s: %s", leak, got)
		}
	}
	if !strings.HasPrefix(got, `{"accessToken":null,"expireIn":5,"refreshToken":null,`) || !strings.Contains(got, `"openId":"oid"`) || !strings.Contains(got, `"scope":"sc"`) {
		t.Errorf("got %s", got)
	}
	if !strings.HasSuffix(got, `"oauthCallbackConfirmed":null,"username":null,"corpId":null}`) {
		t.Errorf("字段顺序: %s", got)
	}
	long := AuthToken{OpenID: s(strings.Repeat("x", 2000))}
	if must(t)(long.RawTokenJSON()) != `{"truncated":true}` {
		t.Error("过长令牌 JSON 应替换")
	}
}

// must 取出没有出错的结果。
func must(t *testing.T) func(string, error) string {
	return func(text string, err error) string {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
		return text
	}
}

// 不能序列化时返回错误，不当成超过列宽。
func TestRawUserInfoReturnsMarshalError(t *testing.T) {
	if got, err := RawUserInfoJSON(map[string]any{"k": make(chan int)}); err == nil {
		t.Errorf("应返回错误，得到 %s", got)
	}
}
