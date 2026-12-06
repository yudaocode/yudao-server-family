package provider

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"math"
	"net"
	"net/http"
	"strconv"
	"strings"
	"syscall"
	"time"

	goredis "github.com/redis/go-redis/v9"
)

// ErrAuthorizeUnsupported 小程序、支付宝没有授权地址（JustAuth 抛 UnsupportedOperationException）。
// service 按 Java 落入系统异常：「{Source.Name()} 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code」。
var ErrAuthorizeUnsupported = errors.New("该平台不支持获取授权 url")

// 平台错误码的最大长度。
const platformCodeMaxChars = 64

// 单个响应体读取上限。
const maxResponseBytes = 8 << 20

// 登录回传 state 的长度上限（字节）。超过时不查缓存，按 Illegal state 处理（Java 无此上限，但同样查不到）。
const maxStateBytes = 128

// Options 创建 Client 的可替换项，零值（除 Redis 或 State 外）即生产配置。
type Options struct {
	// HTTP 请求平台用的客户端，nil 时用 NewHTTPClient()。自带客户端时须自行禁止跟随重定向。
	HTTP *http.Client
	// BaseOverride 测试用：所有请求改发到该地址（如 http://127.0.0.1:8080），路径与查询串不变，Host 头保留平台域名。
	BaseOverride string
	// Redis 授权 state 存取用，State 为 nil 时据此创建 RedisStateStore。
	Redis goredis.Cmdable
	// State 授权 state 存储，优先于 Redis。
	State StateStore
}

// Client 社交平台客户端，并发安全。
type Client struct {
	http  *http.Client
	base  string
	state StateStore
}

// NewHTTPClient 平台请求用的 HTTP 客户端：连接 10 秒、整体 30 秒超时，不跟随重定向（NewClient 另行加固）。
func NewHTTPClient() *http.Client {
	return &http.Client{
		Timeout: 30 * time.Second,
		Transport: &http.Transport{
			// 不读 HTTP(S)_PROXY 环境变量（Java 的 JustAuth HTTP 客户端默认不走代理），请求里的密钥与授权码不经过代理
			Proxy:               nil,
			DialContext:         (&net.Dialer{Timeout: 10 * time.Second}).DialContext,
			TLSHandshakeTimeout: 10 * time.Second,
			MaxIdleConns:        16,
			IdleConnTimeout:     60 * time.Second,
		},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

// noFollowTransport 去掉 3xx 响应的 Location 头。http.Client 在调用 CheckRedirect 之前就解析 Location，解析失败时
// 返回的错误带着 Location 原文（平台或中间链路可控）；去掉后客户端直接把 3xx 当最终响应返回，既不跟随也不解析。
type noFollowTransport struct{ base http.RoundTripper }

func (t noFollowTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	resp, err := t.base.RoundTrip(req)
	if err == nil && resp.StatusCode >= 300 && resp.StatusCode < 400 {
		resp.Header.Del("Location")
	}
	return resp, err
}

// noFollow 复制一份客户端，统一加上不跟随重定向的策略（调用方传入的客户端也一样）。
func noFollow(client *http.Client) *http.Client {
	hardened := *client
	base := hardened.Transport
	if base == nil {
		base = http.DefaultTransport
	}
	if _, ok := base.(noFollowTransport); !ok {
		hardened.Transport = noFollowTransport{base: base}
	}
	hardened.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return &hardened
}

// NewClient 创建客户端。
func NewClient(opts Options) *Client {
	c := &Client{http: opts.HTTP, base: strings.TrimRight(opts.BaseOverride, "/"), state: opts.State}
	if c.http == nil {
		c.http = NewHTTPClient()
	}
	c.http = noFollow(c.http)
	if c.state == nil && opts.Redis != nil {
		c.state = NewRedisStateStore(opts.Redis)
	}
	return c
}

// AuthorizeRequest 生成授权地址的参数。
type AuthorizeRequest struct {
	Source      Source
	Credentials Credentials
	// RedirectURI 回调地址，按 JustAuth 原样拼接（公众号编码）。
	RedirectURI string
	// State 随机 state（Java 为去掉连字符的 UUID）。
	State string
	// Binding 写入 state 缓存的值，登录时须一致：「租户:用户类型:平台:社交客户端编号」。
	Binding string
}

// LoginRequest 授权码登录的参数。
type LoginRequest struct {
	Source      Source
	Credentials Credentials
	// RedirectURI 管理端登录、绑定不传（同 Java），Gitee、开放平台、QQ、微博因此报 Illegal redirect uri。
	RedirectURI string
	Code        string
	State       string
	// Binding 与生成授权地址时写入 state 缓存的值比较。
	Binding string
}

// Check 对应 JustAuth 构造器：AuthChecker.isSupportedAuth 与 checkConfig，失败返回 *AuthError。
func Check(source Source, cred Credentials, redirectURI string) error {
	supported := cred.ClientID != "" && cred.ClientSecret != ""
	if supported && source == SourceWeChatEnterprise {
		supported = cred.AgentID != ""
	}
	if !supported {
		return statusError(StatusParameterIncomplete, "Parameter incomplete", source)
	}
	if !source.ignoreCheckRedirectURI() {
		httpLike := false
		for _, prefix := range []string{"http://", "https://", "http%3A%2F%2F", "https%3A%2F%2F"} {
			if strings.HasPrefix(redirectURI, prefix) {
				httpLike = true
				break
			}
		}
		if !httpLike {
			return statusError(StatusIllegalRedirectURI, "Illegal redirect uri", source)
		}
	}
	return nil
}

// AuthorizeURL 生成授权地址并把 state 写入缓存。构造检查失败返回 *AuthError；小程序、支付宝返回
// ErrAuthorizeUnsupported（此时不写缓存）；Redis 故障返回其它错误（系统异常）。
func (c *Client) AuthorizeURL(ctx context.Context, req AuthorizeRequest) (string, error) {
	if err := Check(req.Source, req.Credentials, req.RedirectURI); err != nil {
		return "", err
	}
	cred, redirect, state := req.Credentials, req.RedirectURI, req.State
	clientID := formEncode(cred.ClientID)
	var u string
	switch req.Source {
	case SourceWeChatMiniProgram, SourceAlipay:
		return "", ErrAuthorizeUnsupported
	case SourceGitee:
		u = defaultAuthorize("https://gitee.com/oauth/authorize", clientID, redirect, state, "user_info")
	case SourceQQ:
		u = defaultAuthorize("https://graph.qq.com/oauth2.0/authorize", clientID, redirect, state, "get_user_info")
	case SourceWeibo:
		u = defaultAuthorize("https://api.weibo.com/oauth2/authorize", clientID, redirect, state, "all")
	case SourceDingTalkV2:
		u = buildURL("https://login.dingtalk.com/oauth2/challenge.htm", [][2]string{
			{"response_type", "code"}, {"client_id", clientID}, {"scope", "openid"}, {"redirect_uri", redirect},
			{"prompt", "consent"}, {"org_type", ""}, {"corpId", ""}, {"exclusiveLogin", "false"},
			{"exclusiveCorpId", ""}, {"state", state},
		})
	case SourceWeChatEnterprise:
		u = buildURL("https://open.work.weixin.qq.com/wwopen/sso/qrConnect", [][2]string{
			{"appid", clientID}, {"agentid", formEncode(cred.AgentID)}, {"redirect_uri", redirect},
			{"state", state}, {"lang", "zh"},
		})
	case SourceWeChatOpen:
		u = buildURL("https://open.weixin.qq.com/connect/qrconnect", [][2]string{
			{"response_type", "code"}, {"appid", clientID}, {"redirect_uri", redirect},
			{"scope", "snsapi_login"}, {"state", state},
		})
	case SourceWeChatMp:
		u = buildURL("https://open.weixin.qq.com/connect/oauth2/authorize", [][2]string{
			{"appid", clientID}, {"redirect_uri", justAuthEncode(redirect)}, {"response_type", "code"},
			{"scope", "snsapi_userinfo"}, {"state", state + "#wechat_redirect"},
		})
	default:
		return "", fmt.Errorf("社交平台 %d 未知", req.Source)
	}
	store, err := c.stateStore()
	if err != nil {
		return "", err
	}
	if err := store.Save(ctx, state, req.Binding); err != nil {
		return "", err
	}
	return u, nil
}

func (c *Client) stateStore() (StateStore, error) {
	if c.state == nil {
		return nil, errors.New("社交授权 state 存储未配置")
	}
	return c.state, nil
}

// Login 对应 JustAuth login：构造检查 → 校验 code → 校验 state（未忽略时）→ 换取令牌 → 获取用户。
// 授权失败返回 *AuthError（用 errors.As 取出）；Redis 故障等其它错误按系统异常处理。
// state 的值等于 Binding 时原子删除并通过，不等时不删除、不通过。
func (c *Client) Login(ctx context.Context, req LoginRequest) (*AuthUser, error) {
	source := req.Source
	if err := Check(source, req.Credentials, req.RedirectURI); err != nil {
		return nil, err
	}
	if req.Code == "" {
		return nil, statusError(StatusIllegalCode, "Illegal code", source)
	}
	if !source.ignoreCheckState() {
		ok := false
		// 服务端签发的 state 为 32 位十六进制，空值或超长的输入直接判非法，不查缓存
		if req.State != "" && len(req.State) <= maxStateBytes {
			store, err := c.stateStore()
			if err != nil {
				return nil, err
			}
			if ok, err = store.Consume(ctx, req.State, req.Binding); err != nil {
				return nil, err
			}
		}
		if !ok {
			return nil, statusError(StatusIllegalState, "Illegal state", source)
		}
	}
	var (
		user *AuthUser
		err  error
	)
	switch source {
	case SourceDingTalkV2:
		user, err = c.dingTalkLogin(ctx, req)
	case SourceWeChatEnterprise:
		user, err = c.weComLogin(ctx, req)
	case SourceWeChatMp:
		user, err = c.weChatMpLogin(ctx, req)
	case SourceWeChatMiniProgram:
		user, err = c.weChatMiniLogin(ctx, req)
	default:
		// 构造时已因回调地址为空失败；回调地址非空时（仅授权地址接口）不会走到这里
		err = failure("暂不支持该平台的授权码登录", source)
	}
	if err != nil {
		return nil, err
	}
	return user, nil
}

// ---------- 钉钉（新版） ----------

func (c *Client) dingTalkLogin(ctx context.Context, req LoginRequest) (*AuthUser, error) {
	const host = "api.dingtalk.com"
	source := req.Source
	body, _ := marshal(map[string]any{
		"grantType":    "authorization_code",
		"clientId":     req.Credentials.ClientID,
		"clientSecret": req.Credentials.ClientSecret,
		"code":         req.Code,
	})
	object, err := c.send(ctx, source, http.MethodPost, host, "/v1.0/oauth2/userAccessToken", nil, []byte(body))
	if err != nil {
		return nil, err
	}
	if _, ok := object["accessToken"]; !ok {
		return nil, failure(platformError(getString(object, "code")), source)
	}
	token := AuthToken{
		AccessToken:  getString(object, "accessToken"),
		RefreshToken: getString(object, "refreshToken"),
		ExpireIn:     getInt(object, "expireIn"),
		CorpID:       getString(object, "corpId"),
	}
	user, err := c.send(ctx, source, http.MethodGet, host, "/v1.0/contact/users/me",
		[][2]string{{"x-acs-dingtalk-access-token", deref(token.AccessToken)}}, nil)
	if err != nil {
		return nil, err
	}
	token.OpenID = getString(user, "openId")
	token.UnionID = getString(user, "unionId")
	return &AuthUser{
		UUID:        deref(getString(user, "unionId")),
		Nickname:    getString(user, "nick"),
		Avatar:      getString(user, "avatarUrl"),
		Token:       token,
		RawUserInfo: user,
	}, nil
}

// ---------- 企业微信（扫码） ----------

// weComCheck 对应 AbstractAuthWeChatEnterpriseRequest#checkResponse：errcode 非 0 时失败。
func weComCheck(object map[string]any, source Source) error {
	errcode := getInt(object, "errcode")
	if _, ok := object["errcode"]; ok && errcode != 0 {
		return failure(platformError(ptr(strconv.Itoa(int(errcode)))), source)
	}
	return nil
}

func (c *Client) weComLogin(ctx context.Context, req LoginRequest) (*AuthUser, error) {
	const host = "qyapi.weixin.qq.com"
	source := req.Source
	get := func(path string, params ...[2]string) (map[string]any, error) {
		object, err := c.send(ctx, source, http.MethodGet, host, query(path, params), nil, nil)
		if err != nil {
			return nil, err
		}
		return object, weComCheck(object, source)
	}
	object, err := get("/cgi-bin/gettoken", [2]string{"corpid", req.Credentials.ClientID},
		[2]string{"corpsecret", req.Credentials.ClientSecret})
	if err != nil {
		return nil, err
	}
	token := AuthToken{AccessToken: getString(object, "access_token"), ExpireIn: getInt(object, "expires_in"), Code: ptr(req.Code)}
	accessToken := deref(token.AccessToken)
	info, err := get("/cgi-bin/user/getuserinfo", [2]string{"access_token", accessToken}, [2]string{"code", req.Code})
	if err != nil {
		return nil, err
	}
	if _, ok := info["UserId"]; !ok {
		return nil, statusError(StatusUnidentifiedPlatform, "Unidentified platform", source)
	}
	userID := deref(getString(info, "UserId"))
	userTicket := deref(getString(info, "user_ticket"))
	detail, err := get("/cgi-bin/user/get", [2]string{"access_token", accessToken}, [2]string{"userid", userID})
	if err != nil {
		return nil, err
	}
	if userTicket != "" {
		body, _ := marshal(map[string]any{"user_ticket": userTicket})
		sensitive, err := c.send(ctx, source, http.MethodPost, host,
			query("/cgi-bin/auth/getuserdetail", [][2]string{{"access_token", accessToken}}), nil, []byte(body))
		if err != nil {
			return nil, err
		}
		if err := weComCheck(sensitive, source); err != nil {
			return nil, err
		}
		for key, value := range sensitive {
			detail[key] = value
		}
	}
	return &AuthUser{
		UUID:        userID,
		Nickname:    getString(detail, "alias"),
		Avatar:      getString(detail, "avatar"),
		Token:       token,
		RawUserInfo: detail,
	}, nil
}

// ---------- 微信公众号 ----------

// weChatMpCheck 对应 AuthWeChatMpRequest#checkResponse：只要有 errcode 就失败（包括 0），错误码取平台的，
// 文案为本地文案，无后缀。
func weChatMpCheck(object map[string]any) error {
	if _, ok := object["errcode"]; ok {
		errcode := getInt(object, "errcode")
		return &AuthError{Code: int(errcode), Msg: platformError(ptr(strconv.Itoa(int(errcode))))}
	}
	return nil
}

func (c *Client) weChatMpLogin(ctx context.Context, req LoginRequest) (*AuthUser, error) {
	const host = "api.weixin.qq.com"
	source := req.Source
	object, err := c.send(ctx, source, http.MethodGet, host, query("/sns/oauth2/access_token", [][2]string{
		{"appid", req.Credentials.ClientID}, {"secret", req.Credentials.ClientSecret},
		{"code", req.Code}, {"grant_type", "authorization_code"},
	}), nil, nil)
	if err != nil {
		return nil, err
	}
	if err := weChatMpCheck(object); err != nil {
		return nil, err
	}
	token := AuthToken{
		AccessToken:  getString(object, "access_token"),
		RefreshToken: getString(object, "refresh_token"),
		ExpireIn:     getInt(object, "expires_in"),
		OpenID:       getString(object, "openid"),
		Scope:        getString(object, "scope"),
		SnapshotUser: getInt(object, "is_snapshotuser") == 1,
	}
	openID := deref(token.OpenID)
	if scope := deref(token.Scope); scope != "" && !strings.Contains(scope, "snsapi_userinfo") {
		// snsapi_base：不取用户信息。fastjson 序列化令牌：不输出 null，键按字母排序
		text, err := marshal(token)
		if err != nil {
			return nil, err
		}
		decoded, err := unmarshal([]byte(text))
		if err != nil {
			return nil, err
		}
		raw, _ := decoded.(map[string]any)
		for key, value := range raw {
			if value == nil {
				delete(raw, key)
			}
		}
		return &AuthUser{UUID: openID, Token: token, RawUserInfo: raw}, nil
	}
	user, err := c.send(ctx, source, http.MethodGet, host, query("/sns/userinfo", [][2]string{
		{"access_token", deref(token.AccessToken)}, {"openid", openID}, {"lang", "zh_CN"},
	}), nil, nil)
	if err != nil {
		return nil, err
	}
	if err := weChatMpCheck(user); err != nil {
		return nil, err
	}
	if _, ok := user["unionid"]; ok {
		token.UnionID = getString(user, "unionid")
	}
	return &AuthUser{
		UUID:        openID,
		Nickname:    getString(user, "nickname"),
		Avatar:      getString(user, "headimgurl"),
		Token:       token,
		RawUserInfo: user,
	}, nil
}

// ---------- 微信小程序 ----------

func (c *Client) weChatMiniLogin(ctx context.Context, req LoginRequest) (*AuthUser, error) {
	object, err := c.send(ctx, req.Source, http.MethodGet, "api.weixin.qq.com", query("/sns/jscode2session", [][2]string{
		{"appid", req.Credentials.ClientID}, {"secret", req.Credentials.ClientSecret},
		{"js_code", req.Code}, {"grant_type", "authorization_code"},
	}), nil, nil)
	if err != nil {
		return nil, err
	}
	if errcode := getInt(object, "errcode"); errcode != 0 {
		return nil, &AuthError{Code: int(errcode), Msg: platformError(ptr(strconv.Itoa(int(errcode))))}
	}
	openID := getString(object, "openid")
	return &AuthUser{
		UUID:     deref(openID),
		Nickname: ptr(""),
		Avatar:   ptr(""),
		Token: AuthToken{
			OpenID:      openID,
			UnionID:     getString(object, "unionid"),
			AccessToken: getString(object, "session_key"),
		},
	}, nil
}

// ---------- HTTP ----------

// send 请求平台并解析为 JSON 对象。与 JustAuth（simple-http 只取响应体）一样不看 HTTP 状态码：非 2xx 的 JSON 响应照常
// 按平台错误码处理，非 JSON（含 3xx、HTML 错误页）为「社交平台响应不是合法的 JSON」。网络错误、超长与非 JSON 响应只给
// 本地文案，运行日志只记固定分类、状态码与长度（describe），不记请求地址、响应原文与底层错误文本。
func (c *Client) send(ctx context.Context, source Source, method, host, pathAndQuery string, headers [][2]string, body []byte) (map[string]any, error) {
	target := "https://" + host + pathAndQuery
	if c.base != "" {
		target = c.base + pathAndQuery
	}
	var reader io.Reader
	if body != nil {
		reader = bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(ctx, method, target, reader)
	if err != nil {
		slog.Warn("[social] 请求社交平台失败", "source", source.Name(), "error", describe(err))
		return nil, failure("请求社交平台失败", source)
	}
	req.Host = host
	for _, h := range headers {
		req.Header.Set(h[0], h[1])
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	status, text, err := c.do(req)
	if err != nil {
		slog.Warn("[social] 请求社交平台失败", "source", source.Name(), "status", status, "error", describe(err))
		if errors.Is(err, errResponseTooLarge) {
			return nil, failure("社交平台响应过大", source)
		}
		return nil, failure("请求社交平台失败", source)
	}
	value, err := unmarshal(text)
	object, ok := value.(map[string]any)
	if err != nil || !ok {
		slog.Warn("[social] 社交平台的响应不是 JSON 对象", "source", source.Name(), "status", status, "length", len(text))
		return nil, failure("社交平台响应不是合法的 JSON", source)
	}
	if status < 200 || status > 299 {
		slog.Warn("[social] 社交平台返回非 2xx 状态", "source", source.Name(), "status", status)
	}
	return object, nil
}

// errResponseTooLarge 响应体超过 maxResponseBytes。
var errResponseTooLarge = errors.New("响应体过大")

// do 发送请求，返回状态码（没有响应时为 0）与不超过 maxResponseBytes 的响应体，超过时返回 errResponseTooLarge。
func (c *Client) do(req *http.Request) (int, []byte, error) {
	resp, err := c.http.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseBytes+1))
	if err != nil {
		return resp.StatusCode, nil, err
	}
	if len(body) > maxResponseBytes {
		return resp.StatusCode, nil, errResponseTooLarge
	}
	return resp.StatusCode, body, nil
}

// describe 网络错误的固定分类，只用于运行日志。不输出底层错误文本：其中可能有请求地址（查询串含密钥、令牌与授权码）、
// 本端与远端地址，或平台可控的内容（例如无法解析的 Location）。
func describe(err error) string {
	var (
		netErr    net.Error
		dnsErr    *net.DNSError
		certErr   *tls.CertificateVerificationError
		unknownCA x509.UnknownAuthorityError
		hostErr   x509.HostnameError
		recordErr tls.RecordHeaderError
		alertErr  tls.AlertError
		opErr     *net.OpError
	)
	switch {
	case errors.Is(err, errResponseTooLarge):
		return "响应体超过上限"
	case errors.Is(err, context.Canceled):
		return "请求已取消"
	case errors.Is(err, context.DeadlineExceeded), errors.As(err, &netErr) && netErr.Timeout():
		return "超时"
	case errors.As(err, &dnsErr):
		return "域名解析失败"
	case errors.Is(err, syscall.ECONNREFUSED):
		return "连接被拒绝"
	case errors.Is(err, syscall.ECONNRESET), errors.Is(err, io.EOF), errors.Is(err, io.ErrUnexpectedEOF):
		return "连接被关闭"
	case errors.As(err, &certErr), errors.As(err, &unknownCA), errors.As(err, &hostErr):
		return "证书校验失败"
	case errors.As(err, &recordErr), errors.As(err, &alertErr):
		return "TLS 握手失败"
	case errors.As(err, &opErr):
		return "网络错误（" + opErr.Op + "）"
	}
	return "请求失败"
}

// ---------- 辅助 ----------

// formEncode 按 application/x-www-form-urlencoded 编码（同 Rust form_urlencoded）：字母数字与 *-._ 保留，空格为 +。
func formEncode(value string) string {
	const hex = "0123456789ABCDEF"
	var b strings.Builder
	for i := 0; i < len(value); i++ {
		ch := value[i]
		switch {
		case ch >= 'a' && ch <= 'z', ch >= 'A' && ch <= 'Z', ch >= '0' && ch <= '9',
			ch == '*', ch == '-', ch == '.', ch == '_':
			b.WriteByte(ch)
		case ch == ' ':
			b.WriteByte('+')
		default:
			b.WriteByte('%')
			b.WriteByte(hex[ch>>4])
			b.WriteByte(hex[ch&15])
		}
	}
	return b.String()
}

// justAuthEncode 对应 JustAuth 1.16.7 GlobalAuthUtils#urlEncode：URLEncoder.encode(UTF-8) 后把 + 换成 %20、* 换成 %2A
// （它另把 ~、/ 换成 %7E、%2F，URLEncoder 已经编码过这两个）。只有公众号授权地址的 redirect_uri 用它（Rust 用 +，这里与
// JustAuth 一致；探针第 4 组输入覆盖 `*`、`~`）。
func justAuthEncode(value string) string {
	return strings.NewReplacer("+", "%20", "*", "%2A").Replace(formEncode(value))
}

// query 服务端请求的查询串（编码）。
func query(path string, params [][2]string) string {
	parts := make([]string, len(params))
	for i, p := range params {
		parts[i] = formEncode(p[0]) + "=" + formEncode(p[1])
	}
	return path + "?" + strings.Join(parts, "&")
}

// buildURL 对应 JustAuth UrlBuilder#build()：按添加顺序拼接，空值输出为 key=，不编码。
func buildURL(base string, params [][2]string) string {
	sep := "?"
	if strings.Contains(base, "?") {
		sep = "&"
	}
	parts := make([]string, len(params))
	for i, p := range params {
		parts[i] = p[0] + "=" + p[1]
	}
	return base + sep + strings.Join(parts, "&")
}

// defaultAuthorize 对应 AuthDefaultRequest#authorize 加 scope。
func defaultAuthorize(base, clientID, redirect, state, scope string) string {
	return buildURL(buildURL(base, [][2]string{
		{"response_type", "code"}, {"client_id", clientID}, {"redirect_uri", redirect}, {"state", state},
	}), [][2]string{{"scope", scope}})
}

// getString 对应 fastjson getString：字符串原样，其它标量转文本，null、缺失为 nil。
func getString(object map[string]any, key string) *string {
	switch v := object[key].(type) {
	case nil:
		return nil
	case string:
		return &v
	case bool:
		return ptr(strconv.FormatBool(v))
	case interface{ String() string }: // json.Number
		return ptr(v.String())
	default:
		text, err := marshal(v)
		if err != nil {
			return nil
		}
		return &text
	}
}

// getInt 对应 fastjson getIntValue：数字取整数部分，数字文本解析，其它为 0。
func getInt(object map[string]any, key string) int32 {
	switch v := object[key].(type) {
	case interface {
		Int64() (int64, error)
		Float64() (float64, error)
	}: // json.Number
		if i, err := v.Int64(); err == nil {
			return int32(i)
		}
		f, err := v.Float64()
		if err != nil {
			return 0
		}
		// Rust 的 f64 as i64 饱和，再 as i32 截断
		wide := int64(math.MaxInt64)
		switch {
		case f >= math.MaxInt64:
		case f <= math.MinInt64:
			wide = math.MinInt64
		default:
			wide = int64(f)
		}
		return int32(wide)
	case string:
		i, err := strconv.ParseInt(strings.TrimSpace(v), 10, 32)
		if err != nil {
			return 0
		}
		return int32(i)
	}
	return 0
}

// platformError 平台返回的错误：只给本地文案与平台错误码，不带平台的 message/errmsg 原文（其中有 hint、调用方 IP、
// 请求编号等）。错误码只保留由字母、数字与 . _ - 组成且不超过 64 的。
func platformError(code *string) string {
	if code != nil && isPlatformCode(*code) {
		return "社交平台返回错误（错误码 " + *code + "）"
	}
	return "社交平台返回错误"
}

func isPlatformCode(code string) bool {
	if code == "" || len(code) > platformCodeMaxChars {
		return false
	}
	for i := 0; i < len(code); i++ {
		ch := code[i]
		if !(ch >= 'a' && ch <= 'z' || ch >= 'A' && ch <= 'Z' || ch >= '0' && ch <= '9' || ch == '.' || ch == '_' || ch == '-') {
			return false
		}
	}
	return true
}

func ptr[T any](v T) *T { return &v }

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}
