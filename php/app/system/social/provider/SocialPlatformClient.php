<?php

declare(strict_types=1);

namespace app\system\social\provider;

use Psr\Log\LoggerInterface;

/**
 * 社交平台授权（JustAuth 1.16.7 各平台 AuthRequest 的移植，同 Go social/provider、Rust system::social::provider）。
 *
 * - 支持钉钉（新版 DINGTALK_V2）、企业微信扫码、微信公众号、微信小程序的授权码登录，以及 Gitee、微信开放平台、QQ、微博的
 *   授权地址生成。支付宝小程序不支持（构造请求时拒绝）。
 * - 授权 state 绑定租户、用户类型、平台与社交客户端（SocialStateStore），登录时一致才原子删除，一个 state 只能用一次。
 * - 服务端请求的查询参数都做 URL 编码（JustAuth 原样拼接）；授权地址中的 client_id、agentid 编码，回调地址按 JustAuth
 *   原样（公众号按 GlobalAuthUtils#urlEncode 编码）。
 * - 平台返回的错误只给本地文案与平台错误码，平台的 message/errmsg 原文不进入返回与日志；网络错误与非 JSON 响应给本地
 *   文案，运行日志只记固定分类、状态码与长度，不记请求地址与响应原文。与 JustAuth 一样不看 HTTP 状态码。
 * - baseOverride 只供测试：所有请求改发到该地址（路径与查询串不变，Host 头仍是平台域名）。
 */
final class SocialPlatformClient
{
    /** 平台错误码的最大长度。 */
    private const int PLATFORM_CODE_MAX_CHARS = 64;

    /** 登录回传 state 的长度上限（字节）：服务端签发的是 32 位十六进制，超过时不查缓存（Java 同样查不到）。 */
    private const int MAX_STATE_BYTES = 128;

    public function __construct(
        private readonly SocialHttp $http,
        private readonly ?SocialStateStore $state,
        private readonly LoggerInterface $logger,
        private readonly string $baseOverride = '',
    ) {}

    /**
     * Java buildAuthRequest 中凭据与回调地址的校验：平台类型未知报「社交平台未开启」，凭据不完整报「社交平台未配置」，
     * 支付宝小程序报「暂不支持支付宝小程序授权」，再按 JustAuth 构造器检查。redirectUri 为 null 表示管理端登录、绑定不传。
     *
     * @throws SocialAuthException
     */
    public function newRequest(int $socialType, SocialCredentials $credentials, ?string $redirectUri): SocialRequest
    {
        $source = SocialSource::tryFrom($socialType) ?? throw new SocialAuthException(SocialAuthException::FAILURE, '社交平台未开启');
        if (!$credentials->complete($source)) {
            throw new SocialAuthException(SocialAuthException::FAILURE, '社交平台未配置');
        }
        if ($source === SocialSource::Alipay) {
            throw new SocialAuthException(SocialAuthException::FAILURE, '暂不支持支付宝小程序授权');
        }
        $redirect = $redirectUri ?? '';
        self::check($source, $credentials, $redirect);

        return new SocialRequest($this, $source, $credentials, $redirect);
    }

    /**
     * JustAuth 构造器：AuthChecker.isSupportedAuth 与 checkConfig。
     *
     * @throws SocialAuthException
     */
    public static function check(SocialSource $source, SocialCredentials $credentials, string $redirectUri): void
    {
        $supported = $credentials->clientId !== '' && $credentials->clientSecret !== '';
        if ($supported && $source === SocialSource::WeChatEnterprise) {
            $supported = $credentials->agentId !== '';
        }
        if (!$supported) {
            throw SocialAuthException::status(SocialAuthException::PARAMETER_INCOMPLETE, 'Parameter incomplete', $source);
        }
        if ($source->ignoreCheckRedirectUri()) {
            return;
        }
        foreach (['http://', 'https://', 'http%3A%2F%2F', 'https%3A%2F%2F'] as $prefix) {
            if (str_starts_with($redirectUri, $prefix)) {
                return;
            }
        }
        throw SocialAuthException::status(SocialAuthException::ILLEGAL_REDIRECT_URI, 'Illegal redirect uri', $source);
    }

    /**
     * 生成授权地址并把 state 写入缓存。小程序没有授权地址，按 Java（JustAuth 抛 UnsupportedOperationException）落入系统
     * 异常，此时不写缓存。
     *
     * @throws SocialAuthException
     */
    public function authorizeUrl(SocialSource $source, SocialCredentials $credentials, string $redirect, string $state, string $binding): string
    {
        self::check($source, $credentials, $redirect);
        $clientId = self::formEncode($credentials->clientId);
        $url = match ($source) {
            SocialSource::WeChatMiniProgram, SocialSource::Alipay => throw new \RuntimeException(
                $source->sourceName() . ' 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code',
            ),
            SocialSource::Gitee => self::defaultAuthorize('https://gitee.com/oauth/authorize', $clientId, $redirect, $state, 'user_info'),
            SocialSource::QQ => self::defaultAuthorize('https://graph.qq.com/oauth2.0/authorize', $clientId, $redirect, $state, 'get_user_info'),
            SocialSource::Weibo => self::defaultAuthorize('https://api.weibo.com/oauth2/authorize', $clientId, $redirect, $state, 'all'),
            SocialSource::DingTalkV2 => self::buildUrl('https://login.dingtalk.com/oauth2/challenge.htm', [
                ['response_type', 'code'], ['client_id', $clientId], ['scope', 'openid'], ['redirect_uri', $redirect],
                ['prompt', 'consent'], ['org_type', ''], ['corpId', ''], ['exclusiveLogin', 'false'],
                ['exclusiveCorpId', ''], ['state', $state],
            ]),
            SocialSource::WeChatEnterprise => self::buildUrl('https://open.work.weixin.qq.com/wwopen/sso/qrConnect', [
                ['appid', $clientId], ['agentid', self::formEncode($credentials->agentId)], ['redirect_uri', $redirect],
                ['state', $state], ['lang', 'zh'],
            ]),
            SocialSource::WeChatOpen => self::buildUrl('https://open.weixin.qq.com/connect/qrconnect', [
                ['response_type', 'code'], ['appid', $clientId], ['redirect_uri', $redirect],
                ['scope', 'snsapi_login'], ['state', $state],
            ]),
            SocialSource::WeChatMp => self::buildUrl('https://open.weixin.qq.com/connect/oauth2/authorize', [
                ['appid', $clientId], ['redirect_uri', self::justAuthEncode($redirect)], ['response_type', 'code'],
                ['scope', 'snsapi_userinfo'], ['state', $state . '#wechat_redirect'],
            ]),
        };
        $this->stateStore()->save($state, $binding);

        return $url;
    }

    /**
     * JustAuth login：构造检查 → 校验 code → 校验 state（未忽略时，值等于 binding 才原子删除并通过）→ 换取令牌 → 获取用户。
     *
     * @throws SocialAuthException
     */
    public function login(SocialSource $source, SocialCredentials $credentials, string $redirect, string $code, string $state, string $binding): AuthUser
    {
        self::check($source, $credentials, $redirect);
        if ($code === '') {
            throw SocialAuthException::status(SocialAuthException::ILLEGAL_CODE, 'Illegal code', $source);
        }
        if (!$source->ignoreCheckState()) {
            $ok = $state !== '' && strlen($state) <= self::MAX_STATE_BYTES && $this->stateStore()->consume($state, $binding);
            if (!$ok) {
                throw SocialAuthException::status(SocialAuthException::ILLEGAL_STATE, 'Illegal state', $source);
            }
        }

        return match ($source) {
            SocialSource::DingTalkV2 => $this->dingTalkLogin($source, $credentials, $code),
            SocialSource::WeChatEnterprise => $this->weComLogin($source, $credentials, $code),
            SocialSource::WeChatMp => $this->weChatMpLogin($source, $credentials, $code),
            SocialSource::WeChatMiniProgram => $this->weChatMiniLogin($source, $credentials, $code),
            // 构造时已因回调地址为空失败；回调地址非空时（仅授权地址接口）不会走到这里
            default => throw SocialAuthException::failure('暂不支持该平台的授权码登录', $source),
        };
    }

    private function stateStore(): SocialStateStore
    {
        return $this->state ?? throw new \RuntimeException('社交授权 state 存储未配置');
    }

    // ---------- 钉钉（新版） ----------

    private function dingTalkLogin(SocialSource $source, SocialCredentials $credentials, string $code): AuthUser
    {
        $host = 'api.dingtalk.com';
        $body = SocialJson::encode(new JsonObject([
            'grantType' => 'authorization_code',
            'clientId' => $credentials->clientId,
            'clientSecret' => $credentials->clientSecret,
            'code' => $code,
        ]));
        $object = $this->send($source, 'POST', $host, '/v1.0/oauth2/userAccessToken', [], $body);
        if (!$object->has('accessToken')) {
            throw SocialAuthException::failure(self::platformError(SocialJson::getString($object, 'code')), $source);
        }
        $token = new AuthToken();
        $token->accessToken = SocialJson::getString($object, 'accessToken');
        $token->refreshToken = SocialJson::getString($object, 'refreshToken');
        $token->expireIn = SocialJson::getInt($object, 'expireIn');
        $token->corpId = SocialJson::getString($object, 'corpId');
        $user = $this->send($source, 'GET', $host, '/v1.0/contact/users/me', [['x-acs-dingtalk-access-token', $token->accessToken ?? '']], null);
        // JustAuth 不校验这一步：缺少权限等错误时钉钉返回 {code, message}、没有 unionId。日志按平台错误码记（同换令牌），
        // 调用方仍按 Java 报「未获取到用户标识」
        if (SocialCredentials::isBlank(SocialJson::getString($user, 'unionId') ?? '') && $user->has('code')) {
            throw SocialAuthException::userInfoFailure(self::platformError(SocialJson::getString($user, 'code')), $source);
        }
        $token->openId = SocialJson::getString($user, 'openId');
        $token->unionId = SocialJson::getString($user, 'unionId');

        return new AuthUser(
            SocialJson::getString($user, 'unionId') ?? '',
            SocialJson::getString($user, 'nick'),
            SocialJson::getString($user, 'avatarUrl'),
            $token,
            $user,
        );
    }

    // ---------- 企业微信（扫码） ----------

    /**
     * AbstractAuthWeChatEnterpriseRequest#checkResponse：errcode 非 0 时失败。
     */
    private static function weComCheck(JsonObject $object, SocialSource $source): JsonObject
    {
        $errcode = SocialJson::getInt($object, 'errcode');
        if ($object->has('errcode') && $errcode !== 0) {
            throw SocialAuthException::failure(self::platformError((string) $errcode), $source);
        }

        return $object;
    }

    private function weComLogin(SocialSource $source, SocialCredentials $credentials, string $code): AuthUser
    {
        $host = 'qyapi.weixin.qq.com';
        $get = function (string $path, string ...$params) use ($source, $host): JsonObject {
            $pairs = [];
            for ($i = 0; $i + 1 < count($params); $i += 2) {
                $pairs[] = [$params[$i], $params[$i + 1]];
            }

            return self::weComCheck($this->send($source, 'GET', $host, self::query($path, $pairs), [], null), $source);
        };
        $object = $get('/cgi-bin/gettoken', 'corpid', $credentials->clientId, 'corpsecret', $credentials->clientSecret);
        $token = new AuthToken();
        $token->accessToken = SocialJson::getString($object, 'access_token');
        $token->expireIn = SocialJson::getInt($object, 'expires_in');
        $token->code = $code;
        $accessToken = $token->accessToken ?? '';
        $info = $get('/cgi-bin/user/getuserinfo', 'access_token', $accessToken, 'code', $code);
        if (!$info->has('UserId')) {
            throw SocialAuthException::status(SocialAuthException::UNIDENTIFIED_PLATFORM, 'Unidentified platform', $source);
        }
        $userId = SocialJson::getString($info, 'UserId') ?? '';
        $userTicket = SocialJson::getString($info, 'user_ticket') ?? '';
        $detail = $get('/cgi-bin/user/get', 'access_token', $accessToken, 'userid', $userId);
        if ($userTicket !== '') {
            $body = SocialJson::encode(new JsonObject(['user_ticket' => $userTicket]));
            $sensitive = self::weComCheck(
                $this->send($source, 'POST', $host, self::query('/cgi-bin/auth/getuserdetail', [['access_token', $accessToken]]), [], $body),
                $source,
            );
            // 敏感信息覆盖同名键；头像在合并之后取，与原始数据一致（同 Go、Rust）
            foreach ($sensitive->entries as $key => $value) {
                $detail->entries[$key] = $value;
            }
        }

        return new AuthUser($userId, SocialJson::getString($detail, 'alias'), SocialJson::getString($detail, 'avatar'), $token, $detail);
    }

    // ---------- 微信公众号 ----------

    /**
     * AuthWeChatMpRequest#checkResponse：只要有 errcode 就失败（包括 0），错误码取平台的，文案为本地文案，无后缀。
     */
    private static function weChatMpCheck(JsonObject $object): JsonObject
    {
        if ($object->has('errcode')) {
            $errcode = SocialJson::getInt($object, 'errcode');

            throw new SocialAuthException($errcode, self::platformError((string) $errcode));
        }

        return $object;
    }

    private function weChatMpLogin(SocialSource $source, SocialCredentials $credentials, string $code): AuthUser
    {
        $host = 'api.weixin.qq.com';
        $object = self::weChatMpCheck($this->send($source, 'GET', $host, self::query('/sns/oauth2/access_token', [
            ['appid', $credentials->clientId], ['secret', $credentials->clientSecret], ['code', $code], ['grant_type', 'authorization_code'],
        ]), [], null));
        $token = new AuthToken();
        $token->accessToken = SocialJson::getString($object, 'access_token');
        $token->refreshToken = SocialJson::getString($object, 'refresh_token');
        $token->expireIn = SocialJson::getInt($object, 'expires_in');
        $token->openId = SocialJson::getString($object, 'openid');
        $token->scope = SocialJson::getString($object, 'scope');
        $token->snapshotUser = SocialJson::getInt($object, 'is_snapshotuser') === 1;
        $openId = $token->openId ?? '';
        $scope = $token->scope ?? '';
        if ($scope !== '' && !str_contains($scope, 'snsapi_userinfo')) {
            // snsapi_base：不取用户信息，原始数据为令牌（fastjson 序列化：不输出 null）
            return new AuthUser($openId, null, null, $token, new JsonObject(array_filter($token->fields(), static fn(mixed $value): bool => $value !== null)));
        }
        $user = self::weChatMpCheck($this->send($source, 'GET', $host, self::query('/sns/userinfo', [
            ['access_token', $token->accessToken ?? ''], ['openid', $openId], ['lang', 'zh_CN'],
        ]), [], null));
        if ($user->has('unionid')) {
            $token->unionId = SocialJson::getString($user, 'unionid');
        }

        return new AuthUser($openId, SocialJson::getString($user, 'nickname'), SocialJson::getString($user, 'headimgurl'), $token, $user);
    }

    // ---------- 微信小程序 ----------

    private function weChatMiniLogin(SocialSource $source, SocialCredentials $credentials, string $code): AuthUser
    {
        $object = $this->send($source, 'GET', 'api.weixin.qq.com', self::query('/sns/jscode2session', [
            ['appid', $credentials->clientId], ['secret', $credentials->clientSecret], ['js_code', $code], ['grant_type', 'authorization_code'],
        ]), [], null);
        $errcode = SocialJson::getInt($object, 'errcode');
        if ($errcode !== 0) {
            throw new SocialAuthException($errcode, self::platformError((string) $errcode));
        }
        $token = new AuthToken();
        $token->openId = SocialJson::getString($object, 'openid');
        $token->unionId = SocialJson::getString($object, 'unionid');
        $token->accessToken = SocialJson::getString($object, 'session_key');

        return new AuthUser($token->openId ?? '', '', '', $token, null);
    }

    // ---------- HTTP ----------

    /**
     * 请求平台并解析为 JSON 对象。非 2xx 的 JSON 响应照常按平台错误码处理（同 JustAuth），非 JSON（含 3xx、HTML 错误页）为
     * 「社交平台响应不是合法的 JSON」。
     *
     * @param list<array{0: string, 1: string}> $headers
     */
    private function send(SocialSource $source, string $method, string $host, string $pathAndQuery, array $headers, ?string $body): JsonObject
    {
        $target = ($this->baseOverride !== '' ? $this->baseOverride : 'https://' . $host) . $pathAndQuery;
        if ($body !== null) {
            $headers[] = ['Content-Type', 'application/json'];
        }
        try {
            [$status, $text] = $this->http->request($method, $target, $host, $headers, $body);
        } catch (SocialHttpException $e) {
            $this->logger->warning('[social] 请求社交平台失败', ['source' => $source->sourceName(), 'status' => $e->status, 'error' => $e->getMessage()]);

            throw SocialAuthException::failure($e->getMessage() === SocialHttpException::TOO_LARGE ? '社交平台响应过大' : '请求社交平台失败', $source);
        }
        try {
            $value = SocialJson::decode($text);
        } catch (\UnexpectedValueException) {
            $value = null;
        }
        if (!$value instanceof JsonObject) {
            $this->logger->warning('[social] 社交平台的响应不是 JSON 对象', ['source' => $source->sourceName(), 'status' => $status, 'length' => strlen($text)]);

            throw SocialAuthException::failure('社交平台响应不是合法的 JSON', $source);
        }
        if ($status < 200 || $status > 299) {
            $this->logger->warning('[social] 社交平台返回非 2xx 状态', ['source' => $source->sourceName(), 'status' => $status]);
        }

        return $value;
    }

    // ---------- 辅助 ----------

    /**
     * application/x-www-form-urlencoded 编码（同 Go formEncode、Rust form_urlencoded）：字母数字与 *-._ 保留，空格为 +。
     */
    public static function formEncode(string $value): string
    {
        // 按字节处理：先编码安全字符与空格以外的字节（含 +），再把空格换成 +
        $encoded = (string) preg_replace_callback('/[^A-Za-z0-9*\-._ ]/', static fn(array $m): string => sprintf('%%%02X', ord($m[0])), $value);

        return str_replace(' ', '+', $encoded);
    }

    /**
     * JustAuth 1.16.7 GlobalAuthUtils#urlEncode：URLEncoder.encode(UTF-8) 后把 + 换成 %20、* 换成 %2A。只有公众号授权地址的
     * redirect_uri 用它。
     */
    public static function justAuthEncode(string $value): string
    {
        return strtr(self::formEncode($value), ['+' => '%20', '*' => '%2A']);
    }

    /**
     * 服务端请求的查询串（键与值都编码）。
     *
     * @param list<array{0: string, 1: string}> $params
     */
    private static function query(string $path, array $params): string
    {
        $parts = array_map(static fn(array $p): string => self::formEncode($p[0]) . '=' . self::formEncode($p[1]), $params);

        return $path . '?' . implode('&', $parts);
    }

    /**
     * JustAuth UrlBuilder#build()：按添加顺序拼接，空值输出为 key=，不编码。
     *
     * @param list<array{0: string, 1: string}> $params
     */
    private static function buildUrl(string $base, array $params): string
    {
        $parts = array_map(static fn(array $p): string => $p[0] . '=' . $p[1], $params);

        return $base . (str_contains($base, '?') ? '&' : '?') . implode('&', $parts);
    }

    /**
     * AuthDefaultRequest#authorize 加 scope。
     */
    private static function defaultAuthorize(string $base, string $clientId, string $redirect, string $state, string $scope): string
    {
        return self::buildUrl(self::buildUrl($base, [
            ['response_type', 'code'], ['client_id', $clientId], ['redirect_uri', $redirect], ['state', $state],
        ]), [['scope', $scope]]);
    }

    /**
     * 平台返回的错误：只给本地文案与平台错误码，不带平台的 message/errmsg 原文（其中有 hint、调用方 IP、请求编号等）。错误码
     * 只保留由字母、数字与 . _ - 组成且不超过 64 的。
     */
    public static function platformError(?string $code): string
    {
        if ($code !== null && $code !== '' && strlen($code) <= self::PLATFORM_CODE_MAX_CHARS && preg_match('/^[A-Za-z0-9._-]+$/D', $code) === 1) {
            return '社交平台返回错误（错误码 ' . $code . '）';
        }

        return '社交平台返回错误';
    }
}
