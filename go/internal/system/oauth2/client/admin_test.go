package client

import (
	"testing"

	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

func ptr[T any](v T) *T { return &v }

// JacksonTypeHandler 写 List<String>：null 为 NULL，null 成员写 null，字符串按 Jackson 转义。
func TestEncodeList(t *testing.T) {
	if encodeList(nil) != nil {
		t.Error("null 应为 NULL")
	}
	for _, item := range []struct {
		list []*string
		want string
	}{
		{[]*string{}, "[]"},
		{[]*string{ptr("a"), nil, ptr("b")}, `["a",null,"b"]`},
		{[]*string{ptr("引号\"与\\反斜杠\n<>& ")}, `["引号\"与\\反斜杠\n<>&` + " " + `"]`},
	} {
		if got := encodeList(item.list); got == nil || *got != item.want {
			t.Errorf("encodeList = %v，期望 %s", got, item.want)
		}
	}
}

// @AssertTrue isAdditionalInformationJson：空串通过，其它按 hutool isTypeJSON（去空白后首尾为 {} 或 []）。
func TestSaveReqCheck(t *testing.T) {
	for value, want := range map[string]string{
		"": "", "{}": "", " [1] ": "", "{not json}": "", "abc": "附加信息必须是 JSON 格式", "{": "附加信息必须是 JSON 格式",
	} {
		req := OAuth2ClientSaveReqVO{AdditionalInformation: ptr(value)}
		if got := req.Check(); got != want {
			t.Errorf("%q: %q", value, got)
		}
	}
	if got := (&OAuth2ClientSaveReqVO{}).Check(); got != "" {
		t.Errorf("null: %q", got)
	}
}

// 列表列按 JacksonTypeHandler 读取：NULL 为 null，历史数据里的数字、布尔转成字符串，不是数组时报错。
func TestRespOfLists(t *testing.T) {
	resp, err := RespOf(model.OAuth2Client{ID: 1, RedirectURIs: ptr(`["https://a"]`), Scopes: ptr(`[1,true,null,"x"]`)})
	if err != nil {
		t.Fatal(err)
	}
	if resp.AuthorizedGrantTypes != nil || len(resp.RedirectURIs) != 1 || len(resp.Scopes) != 4 {
		t.Errorf("%+v", resp)
	}
	if _, err := RespOf(model.OAuth2Client{Scopes: ptr(`{"a":1}`)}); err == nil {
		t.Error("对象应报错")
	}
}

// List<@NotEmpty @URL String> redirectUris：成员的文案取集合字段的 msg 标签，null 成员同 @NotEmpty，空集合通过 @NotNull。
func TestSaveReqRedirectURIMessages(t *testing.T) {
	base := func(uris []*string) *OAuth2ClientSaveReqVO {
		return &OAuth2ClientSaveReqVO{
			ClientID: ptr("c"), Secret: ptr("s"), Name: ptr("n"), Logo: ptr("https://a.example.com/l.png"), Status: ptr(int32(0)),
			AccessTokenValiditySeconds: ptr(int32(1)), RefreshTokenValiditySeconds: ptr(int32(1)), RedirectURIs: uris,
			AuthorizedGrantTypes: []*string{ptr("password")},
		}
	}
	for _, item := range []struct {
		uris []*string
		want string
	}{
		{nil, "[400] 请求参数不正确:可重定向的 URI 地址不能为空"},
		{[]*string{}, ""},
		{[]*string{ptr("https://a.example.com/cb")}, ""},
		{[]*string{ptr("https://a.example.com/cb"), ptr("")}, "[400] 请求参数不正确:重定向的 URI 不能为空"},
		{[]*string{nil}, "[400] 请求参数不正确:重定向的 URI 不能为空"},
		{[]*string{ptr("x")}, "[400] 请求参数不正确:重定向的 URI 格式不正确"},
	} {
		got := ""
		if err := web.Validate(base(item.uris)); err != nil {
			got = err.Error()
		}
		if got != item.want {
			t.Errorf("%v: got %q，期望 %q", item.uris, got, item.want)
		}
	}
}
