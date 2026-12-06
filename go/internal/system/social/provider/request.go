package provider

import (
	"context"
)

// Request 一次授权请求，对应 Java buildAuthRequest 得到的 JustAuth AuthRequest：已绑定平台、凭据与回调地址。
// 含密钥，不要写进日志。
type Request struct {
	client      *Client
	source      Source
	credentials Credentials
	redirectURI string
}

// Source 请求的平台。
func (r *Request) Source() Source { return r.source }

// NewRequest 对应 Java buildAuthRequest 中凭据与回调地址的校验：平台类型未知报「社交平台未开启」，凭据不完整报
// 「社交平台未配置」，支付宝小程序报「暂不支持支付宝小程序授权」，再按 JustAuth 构造器检查（参数不全、回调地址不合法）。
// 失败都返回 *AuthError，service 用 Msg 作为授权失败原因。redirectURI 为 nil 表示管理端登录、绑定不传回调地址。
func (c *Client) NewRequest(socialType int32, cred Credentials, redirectURI *string) (*Request, error) {
	source, ok := SourceOf(socialType)
	if !ok {
		return nil, &AuthError{Code: StatusFailure, Msg: "社交平台未开启"}
	}
	if !cred.Complete(source) {
		return nil, &AuthError{Code: StatusFailure, Msg: "社交平台未配置"}
	}
	if source == SourceAlipay {
		return nil, &AuthError{Code: StatusFailure, Msg: "暂不支持支付宝小程序授权"}
	}
	redirect := ""
	if redirectURI != nil {
		redirect = *redirectURI
	}
	if err := Check(source, cred, redirect); err != nil {
		return nil, err
	}
	return &Request{client: c, source: source, credentials: cred, redirectURI: redirect}, nil
}

// AuthorizeURL 生成授权地址并把 state 写入缓存，binding 为「租户:用户类型:平台:社交客户端编号」。小程序返回
// ErrAuthorizeUnsupported，Redis 故障返回其它错误（系统异常）。
func (r *Request) AuthorizeURL(ctx context.Context, state, binding string) (string, error) {
	return r.client.AuthorizeURL(ctx, AuthorizeRequest{
		Source: r.source, Credentials: r.credentials, RedirectURI: r.redirectURI, State: state, Binding: binding,
	})
}

// Login 授权码登录。授权失败返回 *AuthError（Code、Msg），Redis 故障等其它错误按系统异常处理。
// AuthUser.UUID 为空时 service 报「未获取到用户标识」。
func (r *Request) Login(ctx context.Context, code, state, binding string) (*AuthUser, error) {
	return r.client.Login(ctx, LoginRequest{
		Source: r.source, Credentials: r.credentials, RedirectURI: r.redirectURI, Code: code, State: state, Binding: binding,
	})
}
