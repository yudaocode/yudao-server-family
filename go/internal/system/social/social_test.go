package social

import (
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/social/provider"
)

func ptr[T any](v T) *T { return &v }

// 指纹随凭据变化，不随名称、状态变化；字段按长度前缀拼接，挪动边界不会撞上。
func TestClientFingerprint(t *testing.T) {
	base := model.SocialClient{ID: 1, Name: "a", ClientID: "id", ClientSecret: "secret", Status: 0}
	same := base
	same.Name, same.Status = "b", 1
	if clientFingerprint(&base) != clientFingerprint(&same) {
		t.Error("名称、状态不应改变指纹")
	}
	for name, change := range map[string]func(*model.SocialClient){
		"id":        func(row *model.SocialClient) { row.ID = 2 },
		"clientId":  func(row *model.SocialClient) { row.ClientID = "id2" },
		"secret":    func(row *model.SocialClient) { row.ClientSecret = "secret2" },
		"agentId":   func(row *model.SocialClient) { row.AgentID = ptr("1") },
		"publicKey": func(row *model.SocialClient) { row.PublicKey = ptr("k") },
		"boundary":  func(row *model.SocialClient) { row.ClientID, row.ClientSecret = "ids", "ecret" },
	} {
		changed := base
		change(&changed)
		if clientFingerprint(&base) == clientFingerprint(&changed) {
			t.Errorf("%s 变化后指纹不变", name)
		}
	}
	if got := clientFingerprint(&base); len(got) != 64 || strings.Contains(got, "secret") {
		t.Errorf("指纹 = %q", got)
	}
}

// 接续记录的键按租户、用户类型、平台区分，授权码与 state 只以摘要出现；拼接边界不同的两组得到不同的键。
func TestContinuationKey(t *testing.T) {
	key := continuationKey(1, 2, 20, "code-x", "state-y")
	if !strings.HasPrefix(key, "social_auth_continuation:1:2:20:") || strings.Contains(key, "code-x") ||
		strings.Contains(key, "state-y") {
		t.Errorf("key = %q", key)
	}
	for _, other := range []string{
		continuationKey(2, 2, 20, "code-x", "state-y"), continuationKey(1, 1, 20, "code-x", "state-y"),
		continuationKey(1, 2, 30, "code-x", "state-y"), continuationKey(1, 2, 20, "code-xs", "tate-y"),
	} {
		if other == key {
			t.Errorf("键相同：%q", other)
		}
	}
}

func TestStateBinding(t *testing.T) {
	if got := stateBinding(tenant.Of(7), 2, 20, 9); got != "7:2:20:9" {
		t.Errorf("binding = %q", got)
	}
}

// 昵称、头像按字符截到列宽。
func TestClip(t *testing.T) {
	if got := clip("钉钉用户钉钉用户", 4); got != "钉钉用户" {
		t.Errorf("clip = %q", got)
	}
	if got := clip("abc", 4); got != "abc" {
		t.Errorf("clip = %q", got)
	}
	if got := clip(strings.Repeat("a", 40), nicknameMaxChars); len(got) != 32 {
		t.Errorf("clip = %d", len(got))
	}
}

func TestAuthParamLen(t *testing.T) {
	if !WithinAuthParamLen(nil) || !WithinAuthParamLen(ptr(strings.Repeat("码", 256))) ||
		WithinAuthParamLen(ptr(strings.Repeat("a", 257))) {
		t.Error("长度上限按字符 256")
	}
	bind := SocialUserBindReqVO{Code: ptr(strings.Repeat("a", 257)), State: ptr("s")}
	if got := bind.Check(); got != AuthCodeTooLong {
		t.Errorf("code: %q", got)
	}
	bind = SocialUserBindReqVO{Code: ptr("c"), State: ptr(strings.Repeat("a", 257))}
	if got := bind.Check(); got != AuthStateTooLong {
		t.Errorf("state: %q", got)
	}
}

// @AssertTrue：企业微信要 agentId，支付宝小程序要 publicKey，空串同 null。
func TestSocialClientSaveCheck(t *testing.T) {
	for _, item := range []struct {
		req  SocialClientSaveReqVO
		want string
	}{
		{SocialClientSaveReqVO{SocialType: ptr(provider.SocialTypeWeChatEnterprise)}, "agentId 不能为空"},
		{SocialClientSaveReqVO{SocialType: ptr(provider.SocialTypeWeChatEnterprise), AgentID: ptr("")}, "agentId 不能为空"},
		{SocialClientSaveReqVO{SocialType: ptr(provider.SocialTypeWeChatEnterprise), AgentID: ptr("1")}, ""},
		{SocialClientSaveReqVO{SocialType: ptr(provider.SocialTypeAlipayMini)}, "publicKey 不能为空"},
		{SocialClientSaveReqVO{SocialType: ptr(provider.SocialTypeDingTalk)}, ""},
		{SocialClientSaveReqVO{}, ""},
	} {
		if got := item.req.Check(); got != item.want {
			t.Errorf("%v: %q", *item.req.SocialType, got)
		}
	}
}

// 详情与分页不返回令牌、授权码与 state，原始数据去掉凭据字段；绑定列表只有精简字段。
func TestUserRespOf(t *testing.T) {
	row := model.SocialUser{
		ID: 1, Type: 20, Openid: "u1", Token: ptr("raw-token"), RawTokenInfo: `{"accessToken":"at","expireIn":7200}`,
		Nickname: "n", RawUserInfo: `{"unionId":"u1"}`, Code: "c", State: ptr("s"),
	}
	resp := UserRespOf(row)
	if resp.Token != nil || resp.Code != nil || resp.State != nil {
		t.Errorf("授权材料应为 null：%+v", resp)
	}
	if resp.RawTokenInfo == nil || strings.Contains(*resp.RawTokenInfo, `"at"`) || !strings.Contains(*resp.RawTokenInfo, "7200") {
		t.Errorf("rawTokenInfo = %v", resp.RawTokenInfo)
	}
	if resp.RawUserInfo == nil || *resp.RawUserInfo != `{"unionId":"u1"}` {
		t.Errorf("rawUserInfo = %v", resp.RawUserInfo)
	}
	brief := briefRespOf(row)
	if brief.RawTokenInfo != nil || brief.RawUserInfo != nil || brief.CreateTime != nil || brief.Openid != "u1" {
		t.Errorf("brief = %+v", brief)
	}
}
