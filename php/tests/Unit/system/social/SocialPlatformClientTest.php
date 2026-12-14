<?php

declare(strict_types=1);

namespace tests\Unit\system\social;

use app\system\social\provider\SocialAuthException;
use app\system\social\provider\SocialCredentials;
use app\system\social\provider\SocialHttpException;
use app\system\social\provider\SocialPlatformClient;
use app\system\social\provider\SocialSanitize;
use app\system\social\provider\SocialSource;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/**
 * 社交平台请求层（同 Go social/provider 的 authorize_test、login_test）：平台由 FakeSocialHttp 代替，不访问真实平台。
 */
final class SocialPlatformClientTest extends TestCase
{
    private const string BINDING = '1:2:20:7';

    /**
     * @param \Closure(string, array<string, string>, ?string): array{0: int, 1: string} $handler
     * @return array{0: SocialPlatformClient, 1: FakeSocialHttp, 2: MemoryStateStore}
     */
    private static function client(\Closure $handler, ?string $state = 'st'): array
    {
        $http = new FakeSocialHttp($handler);
        $store = new MemoryStateStore();
        if ($state !== null) {
            $store->data[$state] = self::BINDING;
        }

        return [new SocialPlatformClient($http, $store, new NullLogger(), 'http://127.0.0.1:9'), $http, $store];
    }

    /**
     * @return array{0: int, 1: string}
     */
    private static function json(string $body, int $status = 200): array
    {
        return [$status, $body];
    }

    private static function authError(\Closure $call): SocialAuthException
    {
        try {
            $call();
        } catch (SocialAuthException $e) {
            return $e;
        }
        self::fail('应授权失败');
    }

    /**
     * testdata 由 JustAuth 1.16.7 实际生成（Go 的 social/provider/testdata/authorize-probe.txt，每行
     * case|client_id|agent_id|redirect_uri|state|authorize_url）。JustAuth 不编码 client_id、agentid，PHP（同 Go、Rust）编码，
     * 含特殊字符的用例把期望里的原文替换为编码值；其它部分逐字符一致。
     */
    public function testAuthorizeUrlMatchesJustAuthProbe(): void
    {
        $sources = [
            'GITEE' => SocialSource::Gitee, 'DINGTALK' => SocialSource::DingTalkV2, 'WECHAT_ENTERPRISE' => SocialSource::WeChatEnterprise,
            'WECHAT_MP' => SocialSource::WeChatMp, 'WECHAT_OPEN' => SocialSource::WeChatOpen, 'QQ' => SocialSource::QQ, 'WEIBO' => SocialSource::Weibo,
        ];
        $lines = file(__DIR__ . '/../../../fixtures/system/social/authorize-probe.txt', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount(28, $lines);
        $seen = [];
        foreach ($lines as $line) {
            $fields = explode('|', $line);
            self::assertCount(6, $fields, $line);
            [$name, $clientId, $agentId, $redirect, $state, $want] = $fields;
            $want = self::replaceOnce($want, 'client_id=' . $clientId, 'client_id=' . SocialPlatformClient::formEncode($clientId));
            $want = self::replaceOnce($want, 'appid=' . $clientId, 'appid=' . SocialPlatformClient::formEncode($clientId));
            $want = self::replaceOnce($want, 'agentid=' . $agentId, 'agentid=' . SocialPlatformClient::formEncode($agentId));
            $store = new MemoryStateStore();
            $client = new SocialPlatformClient(new FakeSocialHttp(static fn(): array => self::fail('不应请求平台')), $store, new NullLogger());
            $got = $client->authorizeUrl($sources[$name], new SocialCredentials($clientId, 'secret', $agentId), $redirect, $state, '1:1:' . $name);
            self::assertSame($want, $got, $name . '(' . $redirect . ')');
            self::assertSame([$state => '1:1:' . $name], $store->data);
            $seen[$name] = ($seen[$name] ?? 0) + 1;
        }
        self::assertSame(array_fill_keys(array_keys($sources), 4), $seen);
    }

    private static function replaceOnce(string $subject, string $search, string $replace): string
    {
        $pos = strpos($subject, $search);

        return $pos === false ? $subject : substr_replace($subject, $replace, $pos, strlen($search));
    }

    public function testAuthorizeUnsupportedAndPreChecks(): void
    {
        $store = new MemoryStateStore();
        $client = new SocialPlatformClient(new FakeSocialHttp(static fn(): array => self::fail('不应请求平台')), $store, new NullLogger());
        $cred = new SocialCredentials('cid', 'sec');
        try {
            $client->authorizeUrl(SocialSource::WeChatMiniProgram, $cred, '', 'st', 'b');
            self::fail('小程序没有授权地址');
        } catch (SocialAuthException) {
            self::fail('应按系统异常');
        } catch (\RuntimeException $e) {
            self::assertSame('WECHAT_MINI_PROGRAM 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code', $e->getMessage());
        }
        self::assertSame([], $store->data);
        self::assertSame('Illegal redirect uri [GITEE]', self::authError(static fn() => $client->authorizeUrl(SocialSource::Gitee, $cred, 'ftp://x', 'st', 'b'))->getMessage());
        self::assertSame('Parameter incomplete [WECHAT_ENTERPRISE]', self::authError(static fn() => $client->authorizeUrl(SocialSource::WeChatEnterprise, $cred, '', 'st', 'b'))->getMessage());
        // 回调地址前缀可以是编码后的 http%3A%2F%2F
        self::assertStringStartsWith('https://gitee.com/', $client->authorizeUrl(SocialSource::Gitee, $cred, 'https%3A%2F%2Fa', 'st', 'b'));
    }

    public function testNewRequestChecks(): void
    {
        $client = new SocialPlatformClient(new FakeSocialHttp(static fn(): array => self::fail('不应请求平台')), new MemoryStateStore(), new NullLogger());
        $cases = [
            [11, new SocialCredentials('cid', 'sec'), null, '社交平台未开启'],
            [20, new SocialCredentials(' ', 'sec'), null, '社交平台未配置'],
            [30, new SocialCredentials('cid', 'sec', "\u{3000}"), null, '社交平台未配置'],
            [40, new SocialCredentials('cid', 'sec', '', 'pk'), null, '暂不支持支付宝小程序授权'],
            [40, new SocialCredentials('cid', 'sec'), null, '社交平台未配置'],
            [10, new SocialCredentials('cid', 'sec'), null, 'Illegal redirect uri [GITEE]'],
            [50, new SocialCredentials('cid', 'sec'), 'x', 'Illegal redirect uri [QQ]'],
        ];
        foreach ($cases as [$type, $cred, $redirect, $message]) {
            self::assertSame($message, self::authError(static fn() => $client->newRequest($type, $cred, $redirect))->getMessage());
        }
        self::assertSame(SocialSource::DingTalkV2, $client->newRequest(20, new SocialCredentials('cid', 'sec'), null)->source);
    }

    public function testDingTalkLogin(): void
    {
        [$client, $http] = self::client(static function (string $path, array $query, ?string $body): array {
            return match ($path) {
                '/v1.0/oauth2/userAccessToken' => self::json('{"accessToken":"AT","refreshToken":"RT","expireIn":7200,"corpId":"corp"}'),
                '/v1.0/contact/users/me' => self::json('{"openId":"oid","unionId":"uid","nick":"昵称","avatarUrl":"http://a/b.png","mobile":"1","code":"x"}'),
                default => [404, ''],
            };
        });
        $user = $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'the-code', 'st', self::BINDING);
        self::assertSame(['uid', '昵称', 'http://a/b.png'], [$user->uuid, $user->nickname, $user->avatar]);
        self::assertSame('POST', $http->calls[0]['method']);
        self::assertSame('http://127.0.0.1:9/v1.0/oauth2/userAccessToken', $http->calls[0]['url']);
        self::assertSame('application/json', $http->calls[0]['headers']['content-type']);
        // 请求体的键按字典序（同 Go map 序列化）
        self::assertSame('{"clientId":"cid","clientSecret":"sec","code":"the-code","grantType":"authorization_code"}', $http->calls[0]['body']);
        self::assertSame('AT', $http->calls[1]['headers']['x-acs-dingtalk-access-token']);
        self::assertSame(['api.dingtalk.com', 'api.dingtalk.com'], array_column($http->calls, 'host'));
        $wantToken = '{"accessToken":null,"expireIn":7200,"refreshToken":null,"refreshTokenExpireIn":0,"uid":null,"openId":"oid","accessCode":null,'
            . '"unionId":"uid","scope":null,"tokenType":null,"idToken":null,"macAlgorithm":null,"macKey":null,"code":null,"snapshotUser":false,'
            . '"oauthToken":null,"oauthTokenSecret":null,"userId":null,"screenName":null,"oauthCallbackConfirmed":null,"username":null,"corpId":"corp"}';
        self::assertSame($wantToken, $user->token->rawTokenJson());
        self::assertSame('AT', $user->token->accessToken, 'rawTokenJson 不应修改原令牌');
        self::assertSame('{"avatarUrl":"http://a/b.png","mobile":"1","nick":"昵称","openId":"oid","unionId":"uid"}', SocialSanitize::rawUserInfoJson($user->rawUserInfo));
    }

    public function testDingTalkErrorsDoNotLeakPlatformText(): void
    {
        [$client] = self::client(static fn(): array => self::json('{"code":"InvalidAuthenticationCode","message":"secret detail 1.2.3.4","requestid":"r"}', 400));
        $e = self::authError(static fn() => $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'c', 'st', self::BINDING));
        self::assertSame([SocialAuthException::FAILURE, '社交平台返回错误（错误码 InvalidAuthenticationCode） [DINGTALK_V2]'], [$e->status, $e->getMessage()]);

        // 错误码含自由文本时省略
        [$client] = self::client(static fn(): array => self::json('{"code":"bad code, hint: [x]"}'));
        $e = self::authError(static fn() => $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'c', 'st', self::BINDING));
        self::assertSame('社交平台返回错误 [DINGTALK_V2]', $e->getMessage());

        // 没有用户标识时 uuid 为空，由 service 报「未获取到用户标识」
        [$client] = self::client(static fn(string $path): array => $path === '/v1.0/oauth2/userAccessToken' ? self::json('{"accessToken":"AT"}') : self::json('{"nick":"n"}'));
        self::assertSame('', $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'c', 'st', self::BINDING)->uuid);
    }

    /**
     * 第二步取用户返回错误对象（如缺少通讯录权限的 403）：按平台错误码归类（同换令牌，不带平台原文），并标记为没有用户标识，
     * service 照 Java 报「未获取到用户标识」；不再先当作成功（2000）。
     */
    public function testDingTalkUserInfoErrorIsClassifiedAsPlatformError(): void
    {
        [$client, $http] = self::client(static fn(string $path): array => $path === '/v1.0/oauth2/userAccessToken'
            ? self::json('{"accessToken":"AT"}')
            : self::json('{"code":"Forbidden.AccessDenied.AccessTokenPermissionDenied","message":"secret detail","requestid":"r"}', 403));
        $e = self::authError(static fn() => $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'c', 'st', self::BINDING));
        self::assertSame(
            [SocialAuthException::FAILURE, '社交平台返回错误（错误码 Forbidden.AccessDenied.AccessTokenPermissionDenied） [DINGTALK_V2]', true],
            [$e->status, $e->getMessage(), $e->userIdentityMissing],
        );
        self::assertCount(2, $http->calls);

        // 换令牌的错误不带这个标记，原因照常返回
        [$client] = self::client(static fn(): array => self::json('{"code":"InvalidAuthenticationCode"}', 400));
        self::assertFalse(self::authError(static fn() => $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'c', 'st', self::BINDING))->userIdentityMissing);
    }

    public function testWeComLogin(): void
    {
        foreach ([false, true] as $withTicket) {
            [$client, $http] = self::client(static function (string $path, array $query, ?string $body) use ($withTicket): array {
                return match ($path) {
                    '/cgi-bin/gettoken' => self::json('{"errcode":0,"errmsg":"ok","access_token":"AT","expires_in":7200}'),
                    '/cgi-bin/user/getuserinfo' => self::json($withTicket ? '{"errcode":0,"UserId":"zhang","user_ticket":"TICKET"}' : '{"errcode":0,"UserId":"zhang"}'),
                    '/cgi-bin/user/get' => self::json('{"errcode":0,"userid":"zhang","alias":"张","avatar":"http://a/1"}'),
                    '/cgi-bin/auth/getuserdetail' => self::json('{"errcode":0,"mobile":"13800000000","avatar":"http://a/2"}'),
                    default => [404, ''],
                };
            });
            $user = $client->login(SocialSource::WeChatEnterprise, new SocialCredentials('ww id', 'sec&1', '1000'), '', 'c&d', 'st', self::BINDING);
            self::assertSame(['zhang', '张', 'c&d', 7200], [$user->uuid, $user->nickname, $user->token->code, $user->token->expireIn]);
            self::assertSame('corpid=ww+id&corpsecret=sec%261', $http->calls[0]['rawQuery']);
            self::assertSame(['access_token' => 'AT', 'code' => 'c&d'], $http->calls[1]['query']);
            self::assertSame(['access_token' => 'AT', 'userid' => 'zhang'], $http->calls[2]['query']);
            self::assertSame(['qyapi.weixin.qq.com'], array_values(array_unique(array_column($http->calls, 'host'))));
            self::assertSame($withTicket, $http->called('/cgi-bin/auth/getuserdetail'));
            if ($withTicket) {
                self::assertSame('{"user_ticket":"TICKET"}', $http->calls[3]['body']);
            }
            // 敏感信息覆盖同名键，头像在合并之后取，与原始数据一致
            $avatar = $withTicket ? 'http://a/2' : 'http://a/1';
            self::assertSame($avatar, $user->avatar);
            self::assertStringContainsString('"avatar":"' . $avatar . '"', SocialSanitize::rawUserInfoJson($user->rawUserInfo));
        }
    }

    public function testWeComErrors(): void
    {
        $cred = new SocialCredentials('ww', 'sec', '1');
        [$client] = self::client(static fn(): array => self::json('{"errcode":40001,"errmsg":"invalid credential, hint: [abc], from ip: 1.2.3.4"}'));
        $e = self::authError(static fn() => $client->login(SocialSource::WeChatEnterprise, $cred, '', 'c', 'st', self::BINDING));
        self::assertSame([SocialAuthException::FAILURE, '社交平台返回错误（错误码 40001） [WECHAT_ENTERPRISE]'], [$e->status, $e->getMessage()]);

        // 没有 UserId（如非企业成员）时不继续请求
        [$client, $http] = self::client(static fn(string $path): array => $path === '/cgi-bin/gettoken'
            ? self::json('{"errcode":0,"access_token":"AT"}') : self::json('{"errcode":0,"OpenId":"o","DeviceId":"d"}'));
        $e = self::authError(static fn() => $client->login(SocialSource::WeChatEnterprise, $cred, '', 'c', 'st', self::BINDING));
        self::assertSame([SocialAuthException::UNIDENTIFIED_PLATFORM, 'Unidentified platform [WECHAT_ENTERPRISE]'], [$e->status, $e->getMessage()]);
        self::assertFalse($http->called('/cgi-bin/user/get'));
    }

    public function testWeChatMpLogin(): void
    {
        [$client, $http] = self::client(static fn(string $path): array => match ($path) {
            '/sns/oauth2/access_token' => self::json('{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_userinfo","is_snapshotuser":1}'),
            '/sns/userinfo' => self::json('{"openid":"OID","nickname":"昵","headimgurl":"http://h","unionid":"UNION"}'),
            default => [404, ''],
        });
        $user = $client->login(SocialSource::WeChatMp, new SocialCredentials('wx1', 'sec'), '', 'c', 'st', self::BINDING);
        self::assertSame(['OID', '昵', 'http://h', 'UNION', true], [$user->uuid, $user->nickname, $user->avatar, $user->token->unionId, $user->token->snapshotUser]);
        self::assertSame(['appid' => 'wx1', 'secret' => 'sec', 'code' => 'c', 'grant_type' => 'authorization_code'], $http->calls[0]['query']);
        self::assertSame(['access_token' => 'AT', 'openid' => 'OID', 'lang' => 'zh_CN'], $http->calls[1]['query']);
        self::assertSame(['api.weixin.qq.com', 'api.weixin.qq.com'], array_column($http->calls, 'host'));
    }

    public function testWeChatMpSnsapiBaseSkipsUserInfo(): void
    {
        [$client, $http] = self::client(static fn(): array => self::json('{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_base"}'));
        $user = $client->login(SocialSource::WeChatMp, new SocialCredentials('wx1', 'sec'), '', 'c', 'st', self::BINDING);
        self::assertCount(1, $http->calls);
        self::assertSame(['OID', null, null], [$user->uuid, $user->nickname, $user->avatar]);
        // 原始数据是不含 null 的令牌，保存前去掉令牌本身，键按字典序
        self::assertSame('{"expireIn":7200,"openId":"OID","refreshTokenExpireIn":0,"scope":"snsapi_base","snapshotUser":false}', SocialSanitize::rawUserInfoJson($user->rawUserInfo));
    }

    public function testWeChatMpErrcodeAlwaysFails(): void
    {
        foreach (['{"errcode":40029,"errmsg":"invalid code, rid: 6123"}' => [40029, '社交平台返回错误（错误码 40029）'], '{"errcode":0,"errmsg":"ok"}' => [0, '社交平台返回错误（错误码 0）']] as $body => $want) {
            [$client] = self::client(static fn(): array => self::json($body));
            $e = self::authError(static fn() => $client->login(SocialSource::WeChatMp, new SocialCredentials('wx1', 'sec'), '', 'c', 'st', self::BINDING));
            self::assertSame($want, [$e->status, $e->getMessage()]);
        }
    }

    public function testWeChatMiniProgramLoginIgnoresState(): void
    {
        $http = new FakeSocialHttp(static fn(): array => self::json('{"openid":"OID","session_key":"SK","unionid":"UN"}'));
        // 无 state、无存储也通过
        $client = new SocialPlatformClient($http, null, new NullLogger());
        $user = $client->login(SocialSource::WeChatMiniProgram, new SocialCredentials('wxm', 'sec'), '', 'c', '', '');
        self::assertSame('/sns/jscode2session', $http->calls[0]['path']);
        self::assertSame(['appid' => 'wxm', 'secret' => 'sec', 'js_code' => 'c', 'grant_type' => 'authorization_code'], $http->calls[0]['query']);
        self::assertSame(['OID', '', '', null], [$user->uuid, $user->nickname, $user->avatar, $user->rawUserInfo]);
        self::assertSame(['SK', 'UN'], [$user->token->accessToken, $user->token->unionId]);
        $raw = $user->token->rawTokenJson();
        self::assertStringNotContainsString('SK', $raw);
        self::assertStringContainsString('"accessToken":null', $raw);
        self::assertStringContainsString('"openId":"OID"', $raw);
        self::assertSame('null', SocialSanitize::rawUserInfoJson($user->rawUserInfo));

        $client = new SocialPlatformClient(new FakeSocialHttp(static fn(): array => self::json('{"errcode":40029,"errmsg":"invalid code"}')), null, new NullLogger());
        $e = self::authError(static fn() => $client->login(SocialSource::WeChatMiniProgram, new SocialCredentials('wxm', 'sec'), '', 'c', '', ''));
        self::assertSame([40029, '社交平台返回错误（错误码 40029）'], [$e->status, $e->getMessage()]);
    }

    public function testLoginPreChecks(): void
    {
        [$client, $http, $store] = self::client(static fn(): array => self::fail('不应请求平台'));
        $cred = new SocialCredentials('cid', 'sec');
        $login = static fn(string $code, string $state, string $binding = self::BINDING) => $client->login(SocialSource::DingTalkV2, $cred, '', $code, $state, $binding);
        $e = self::authError(static fn() => $login('', 'st'));
        self::assertSame([SocialAuthException::ILLEGAL_CODE, 'Illegal code [DINGTALK_V2]'], [$e->status, $e->getMessage()]);
        // 绑定的上下文不符：不通过、不消耗
        self::assertSame('Illegal state [DINGTALK_V2]', self::authError(static fn() => $login('c', 'st', '9:2:20:7'))->getMessage());
        self::assertSame(['st' => self::BINDING], $store->data);
        // 空值、超过 128 字节的 state 不查缓存
        $store->data[str_repeat('s', 129)] = self::BINDING;
        self::assertSame('Illegal state [DINGTALK_V2]', self::authError(static fn() => $login('c', str_repeat('s', 129)))->getMessage());
        self::assertArrayHasKey(str_repeat('s', 129), $store->data);
        self::assertSame('Illegal state [DINGTALK_V2]', self::authError(static fn() => $login('c', ''))->getMessage());
        self::assertSame('Illegal state [DINGTALK_V2]', self::authError(static fn() => $login('c', 'unknown'))->getMessage());
        // 管理端登录不传回调地址：Gitee 等报 Illegal redirect uri
        self::assertSame('Illegal redirect uri [GITEE]', self::authError(static fn() => $client->login(SocialSource::Gitee, $cred, '', 'c', 'st', self::BINDING))->getMessage());
        self::assertSame([], $http->calls);

        // state 用一次后失效
        [$client] = self::client(static fn(string $path): array => $path === '/v1.0/oauth2/userAccessToken' ? self::json('{"accessToken":"AT"}') : self::json('{"unionId":"u"}'));
        self::assertSame('u', $client->login(SocialSource::DingTalkV2, $cred, '', 'c', 'st', self::BINDING)->uuid);
        self::assertSame('Illegal state [DINGTALK_V2]', self::authError(static fn() => $client->login(SocialSource::DingTalkV2, $cred, '', 'c', 'st', self::BINDING))->getMessage());

        $client = new SocialPlatformClient(new FakeSocialHttp(static fn(): array => self::fail('不应请求平台')), null, new NullLogger());
        $this->expectException(\RuntimeException::class);
        $this->expectExceptionMessage('社交授权 state 存储未配置');
        $client->login(SocialSource::DingTalkV2, $cred, '', 'c', 'st', self::BINDING);
    }

    public function testTransportFailuresAndNonJson(): void
    {
        $cases = [
            [static fn(): array => throw new SocialHttpException('连接被拒绝'), '请求社交平台失败 [DINGTALK_V2]'],
            [static fn(): array => throw new SocialHttpException(SocialHttpException::TOO_LARGE, 200), '社交平台响应过大 [DINGTALK_V2]'],
            [static fn(): array => [502, '<html>bad gateway</html>'], '社交平台响应不是合法的 JSON [DINGTALK_V2]'],
            [static fn(): array => [302, ''], '社交平台响应不是合法的 JSON [DINGTALK_V2]'],
            [static fn(): array => [200, '[1]'], '社交平台响应不是合法的 JSON [DINGTALK_V2]'],
            [static fn(): array => [200, '{"a":1} x'], '社交平台响应不是合法的 JSON [DINGTALK_V2]'],
        ];
        foreach ($cases as [$handler, $message]) {
            [$client] = self::client($handler);
            self::assertSame($message, self::authError(static fn() => $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'c', 'st', self::BINDING))->getMessage());
        }
        // 非 2xx 的 JSON 响应照常按平台错误码处理
        [$client] = self::client(static fn(): array => [500, '{"code":"ServiceUnavailable"}']);
        self::assertSame('社交平台返回错误（错误码 ServiceUnavailable） [DINGTALK_V2]', self::authError(static fn() => $client->login(SocialSource::DingTalkV2, new SocialCredentials('cid', 'sec'), '', 'c', 'st', self::BINDING))->getMessage());
    }

    public function testEncodingAndPlatformError(): void
    {
        // 字母数字与 *-._ 保留，空格为 +，~ 编码（同 Go formEncode）
        self::assertSame('a%26b+c%2F%E4%B8%AD*-._%2B%7E', SocialPlatformClient::formEncode('a&b c/中*-._+~'));
        self::assertSame('a%20b%2A%7E%2F', SocialPlatformClient::justAuthEncode('a b*~/'));
        $cases = [
            'InvalidAuthenticationCode' => '社交平台返回错误（错误码 InvalidAuthenticationCode）',
            '40029' => '社交平台返回错误（错误码 40029）',
            'a.b_c-d' => '社交平台返回错误（错误码 a.b_c-d）',
            'bad code' => '社交平台返回错误',
            '' => '社交平台返回错误',
            str_repeat('a', 64) => '社交平台返回错误（错误码 ' . str_repeat('a', 64) . '）',
            str_repeat('a', 65) => '社交平台返回错误',
            "40029\n" => '社交平台返回错误',
        ];
        foreach ($cases as $code => $want) {
            self::assertSame($want, SocialPlatformClient::platformError((string) $code));
        }
        self::assertSame('社交平台返回错误', SocialPlatformClient::platformError(null));
    }
}
