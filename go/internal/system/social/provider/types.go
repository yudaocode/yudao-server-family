// Package provider 社交平台授权，对应 JustAuth 1.16 的 AuthRequest 各平台实现与 Redis 版 AuthStateCache，
// 是 rust/crates/yudao-module-system/src/social/provider.rs 的 Go 移植。
//
//   - 支持钉钉（新版 DINGTALK_V2）、企业微信扫码、微信公众号、微信小程序的授权码登录，以及 Gitee、微信开放平台、QQ、
//     微博的授权地址生成（这四个平台没有 yaml 的 ignore-check-redirect-uri，登录、绑定时回调地址为空，与 Java 一样
//     在构造请求时报 Illegal redirect uri）。支付宝小程序不支持，由 service 拒绝。
//   - 各平台的 ignore-check-redirect-uri、ignore-check-state 取 Java application-*.yaml 的 justauth.type.*；
//     凭据只来自 system_social_client，不内置 yaml 里的示例密钥。
//   - 授权 state 写入 Redis social_auth_state:{state}，24 小时过期，值为租户、用户类型、平台与社交客户端；登录、绑定时
//     值与本次请求一致才原子删除（Lua 比较并删除），一个 state 只能用一次，上下文不符的请求不通过也不消耗它。
//   - 服务端请求的查询参数都做 URL 编码（JustAuth 原样拼接）；授权地址中的 client_id、agentid 编码，回调地址按
//     JustAuth 原样（公众号编码）。
//   - 平台返回的错误只给本地文案与平台错误码，平台的 message/errmsg 原文不进入返回与日志；网络错误与非 JSON 响应给本地
//     文案，详情（去掉请求地址）写运行日志。
//
// 令牌与原始数据的脱敏（RawTokenJSON、RawUserInfoJSON、ScrubJSON）也在本包，Rust 里它们在 service.rs。
package provider

import (
	"fmt"
	"strings"
)

// 社交平台类型，对应 Java SocialTypeEnum。
const (
	SocialTypeGitee            int32 = 10
	SocialTypeDingTalk         int32 = 20
	SocialTypeWeChatEnterprise int32 = 30
	SocialTypeWeChatMp         int32 = 31
	SocialTypeWeChatOpen       int32 = 32
	SocialTypeWeChatMini       int32 = 34
	SocialTypeAlipayMini       int32 = 40
	SocialTypeQQ               int32 = 50
	SocialTypeWeibo            int32 = 60
)

// AllSocialTypes 全部社交平台类型。
var AllSocialTypes = []int32{
	SocialTypeGitee, SocialTypeDingTalk, SocialTypeWeChatEnterprise, SocialTypeWeChatMp, SocialTypeWeChatOpen,
	SocialTypeWeChatMini, SocialTypeAlipayMini, SocialTypeQQ, SocialTypeWeibo,
}

// Source 社交平台，对应 JustAuth 的 AuthDefaultSource。
type Source int

const (
	SourceGitee Source = iota + 1
	SourceDingTalkV2
	SourceWeChatEnterprise
	SourceWeChatMp
	SourceWeChatOpen
	SourceWeChatMiniProgram
	SourceAlipay
	SourceQQ
	SourceWeibo
)

// SourceOf 按社交平台类型取平台，类型未知时 ok 为 false。
func SourceOf(socialType int32) (Source, bool) {
	switch socialType {
	case SocialTypeGitee:
		return SourceGitee, true
	case SocialTypeDingTalk:
		return SourceDingTalkV2, true
	case SocialTypeWeChatEnterprise:
		return SourceWeChatEnterprise, true
	case SocialTypeWeChatMp:
		return SourceWeChatMp, true
	case SocialTypeWeChatOpen:
		return SourceWeChatOpen, true
	case SocialTypeWeChatMini:
		return SourceWeChatMiniProgram, true
	case SocialTypeAlipayMini:
		return SourceAlipay, true
	case SocialTypeQQ:
		return SourceQQ, true
	case SocialTypeWeibo:
		return SourceWeibo, true
	}
	return 0, false
}

// SocialType 返回平台对应的社交平台类型。
func (s Source) SocialType() int32 {
	switch s {
	case SourceGitee:
		return SocialTypeGitee
	case SourceDingTalkV2:
		return SocialTypeDingTalk
	case SourceWeChatEnterprise:
		return SocialTypeWeChatEnterprise
	case SourceWeChatMp:
		return SocialTypeWeChatMp
	case SourceWeChatOpen:
		return SocialTypeWeChatOpen
	case SourceWeChatMiniProgram:
		return SocialTypeWeChatMini
	case SourceAlipay:
		return SocialTypeAlipayMini
	case SourceQQ:
		return SocialTypeQQ
	case SourceWeibo:
		return SocialTypeWeibo
	}
	return 0
}

// Name JustAuth 的 source 名，错误文案的后缀。
func (s Source) Name() string {
	switch s {
	case SourceGitee:
		return "GITEE"
	case SourceDingTalkV2:
		return "DINGTALK_V2"
	case SourceWeChatEnterprise:
		return "WECHAT_ENTERPRISE"
	case SourceWeChatMp:
		return "WECHAT_MP"
	case SourceWeChatOpen:
		return "WECHAT_OPEN"
	case SourceWeChatMiniProgram:
		return "WECHAT_MINI_PROGRAM"
	case SourceAlipay:
		return "ALIPAY"
	case SourceQQ:
		return "QQ"
	case SourceWeibo:
		return "WEIBO"
	}
	return "UNKNOWN"
}

// ignoreCheckRedirectURI yaml 的 ignore-check-redirect-uri（小程序另由 Java AuthRequestFactory 强制打开）。
func (s Source) ignoreCheckRedirectURI() bool {
	switch s {
	case SourceDingTalkV2, SourceWeChatEnterprise, SourceWeChatMp, SourceWeChatMiniProgram, SourceAlipay:
		return true
	}
	return false
}

// ignoreCheckState yaml 的 ignore-check-state。
func (s Source) ignoreCheckState() bool {
	return s == SourceWeChatMiniProgram || s == SourceAlipay
}

// Credentials 社交客户端的凭据，对应 system_social_client 的 client_id、client_secret、agent_id、public_key。
// 含密钥，不要写进日志。
type Credentials struct {
	ClientID     string
	ClientSecret string
	AgentID      string
	PublicKey    string
}

// Complete 社交客户端配置是否完整（Java buildAuthRequest）：客户端编号、密钥非空白；企业微信还要 agentId，
// 支付宝还要公钥。
func (c Credentials) Complete(source Source) bool {
	ok := !isBlank(c.ClientID) && !isBlank(c.ClientSecret)
	if source == SourceWeChatEnterprise {
		ok = ok && !isBlank(c.AgentID)
	}
	if source == SourceAlipay {
		ok = ok && !isBlank(c.PublicKey)
	}
	return ok
}

func isBlank(s string) bool { return strings.TrimSpace(s) == "" }

// JustAuth AuthResponseStatus 中用到的项。
const (
	// StatusFailure 通用失败。
	StatusFailure = 5000
	// StatusParameterIncomplete 参数不全。
	StatusParameterIncomplete = 5002
	// StatusUnidentifiedPlatform 未识别的平台。
	StatusUnidentifiedPlatform = 5005
	// StatusIllegalRedirectURI 回调地址不合法。
	StatusIllegalRedirectURI = 5006
	// StatusIllegalCode 授权码缺失。
	StatusIllegalCode = 5008
	// StatusIllegalState state 不合法。
	StatusIllegalState = 5009
)

// AuthError 授权失败，对应 JustAuth 失败的 AuthResponse。Msg 已带 " [SOURCE]" 后缀（JustAuth 带时）。
// service 层按 Java 的 SOCIAL_USER_AUTH_FAILURE 把 Msg 作为原因返回，Code 只用于日志。
type AuthError struct {
	Code int
	Msg  string
}

func (e *AuthError) Error() string { return e.Msg }

func statusError(code int, msg string, source Source) *AuthError {
	return &AuthError{Code: code, Msg: fmt.Sprintf("%s [%s]", msg, source.Name())}
}

// failure 对应 new AuthException(errorMsg, source)。
func failure(msg string, source Source) *AuthError {
	return &AuthError{Code: StatusFailure, Msg: fmt.Sprintf("%s [%s]", msg, source.Name())}
}

// AuthToken 对应 JustAuth AuthToken。JSON 序列化与 Jackson 一致：字段按声明顺序，null 也输出。含令牌，不要写进日志。
type AuthToken struct {
	AccessToken            *string `json:"accessToken"`
	ExpireIn               int32   `json:"expireIn"`
	RefreshToken           *string `json:"refreshToken"`
	RefreshTokenExpireIn   int32   `json:"refreshTokenExpireIn"`
	UID                    *string `json:"uid"`
	OpenID                 *string `json:"openId"`
	AccessCode             *string `json:"accessCode"`
	UnionID                *string `json:"unionId"`
	Scope                  *string `json:"scope"`
	TokenType              *string `json:"tokenType"`
	IDToken                *string `json:"idToken"`
	MacAlgorithm           *string `json:"macAlgorithm"`
	MacKey                 *string `json:"macKey"`
	Code                   *string `json:"code"`
	SnapshotUser           bool    `json:"snapshotUser"`
	OauthToken             *string `json:"oauthToken"`
	OauthTokenSecret       *string `json:"oauthTokenSecret"`
	UserID                 *string `json:"userId"`
	ScreenName             *string `json:"screenName"`
	OauthCallbackConfirmed *bool   `json:"oauthCallbackConfirmed"`
	Username               *string `json:"username"`
	CorpID                 *string `json:"corpId"`
}

// AuthUser 对应 JustAuth AuthUser 中保存到社交用户的项。含令牌，不要写进日志。
type AuthUser struct {
	// UUID 平台用户标识（openid），平台没给时为空，service 按 Java 报「未获取到用户标识」。
	UUID string
	// Nickname、Avatar 为 nil 表示平台没给（保存时不更新）；小程序为空串。
	Nickname *string
	Avatar   *string
	Token    AuthToken
	// RawUserInfo 平台返回的用户数据（decode 后的 JSON 值，数字为 json.Number）；小程序为 nil，保存为 null。
	RawUserInfo any
}
