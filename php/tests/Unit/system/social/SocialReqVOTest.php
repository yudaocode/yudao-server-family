<?php

declare(strict_types=1);

namespace tests\Unit\system\social;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\system\social\SocialClientSaveReqVO;
use app\system\social\SocialUserBindReqVO;
use app\system\social\SocialUserUnbindReqVO;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * 社交客户端、绑定请求的校验文案（Java SocialClientSaveReqVO、SocialUserBindReqVO 注解，长度限制同 Go），以及测试开关
 * YUDAO_SOCIAL_API_BASE_OVERRIDE 的格式。
 */
final class SocialReqVOTest extends TestCase
{
    /**
     * @return iterable<string, array{array<string, mixed>, ?string}>
     */
    public static function clientCases(): iterable
    {
        $ok = ['name' => 'n', 'socialType' => 20, 'userType' => 2, 'clientId' => 'c', 'clientSecret' => 's', 'status' => 0];
        yield '合法' => [$ok, null];
        yield '缺应用名' => [array_diff_key($ok, ['name' => 1]), '应用名不能为空'];
        yield '平台越界' => [['socialType' => 11] + $ok, '必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]'];
        yield '用户类型越界' => [['userType' => 3] + $ok, '必须在指定范围 [1, 2]'];
        yield '缺密钥' => [['clientSecret' => null] + $ok, '客户端密钥不能为空'];
        yield '状态越界' => [['status' => 2] + $ok, '必须在指定范围 [0, 1]'];
        yield '企业微信缺 agentId' => [['socialType' => 30, 'agentId' => ''] + $ok, 'agentId 不能为空'];
        yield '企业微信有 agentId' => [['socialType' => 30, 'agentId' => '1000'] + $ok, null];
        yield '支付宝缺公钥' => [['socialType' => 40] + $ok, 'publicKey 不能为空'];
        yield '空串密钥照收' => [['clientSecret' => ''] + $ok, null];
    }

    /**
     * @param array<string, mixed> $body
     */
    #[DataProvider('clientCases')]
    public function testClientValidation(array $body, ?string $message): void
    {
        self::assertSame($message === null ? null : '请求参数不正确:' . $message, self::violation(static fn() => SocialClientSaveReqVO::fromJson((object) $body)));
    }

    /**
     * @return iterable<string, array{array<string, mixed>, ?string}>
     */
    public static function bindCases(): iterable
    {
        yield '合法' => [['type' => 20, 'code' => 'c', 'state' => 's'], null];
        yield '缺类型' => [['code' => 'c', 'state' => 's'], '社交平台的类型不能为空'];
        yield '类型越界' => [['type' => 21, 'code' => 'c', 'state' => 's'], '必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]'];
        yield '空授权码' => [['type' => 20, 'code' => '', 'state' => 's'], '授权码不能为空'];
        yield '缺 state' => [['type' => 20, 'code' => 'c'], 'state 不能为空'];
        yield '授权码 256 字' => [['type' => 20, 'code' => str_repeat('码', 256), 'state' => 's'], null];
        yield '授权码过长' => [['type' => 20, 'code' => str_repeat('x', 257), 'state' => 's'], '授权码长度不能超过 256 个字符'];
        // 注解约束都通过后再查长度（同 Go Check）
        yield '授权码过长且缺 state' => [['type' => 20, 'code' => str_repeat('x', 257)], 'state 不能为空'];
        yield 'state 过长' => [['type' => 20, 'code' => 'c', 'state' => str_repeat('s', 257)], 'state 长度不能超过 256 个字符'];
    }

    /**
     * @param array<string, mixed> $body
     */
    #[DataProvider('bindCases')]
    public function testBindValidation(array $body, ?string $message): void
    {
        self::assertSame($message === null ? null : '请求参数不正确:' . $message, self::violation(static fn() => SocialUserBindReqVO::fromJson((object) $body)));
    }

    public function testUnbindIsNotValidated(): void
    {
        $req = SocialUserUnbindReqVO::fromJson(new \stdClass());
        self::assertSame([null, null], [$req->type, $req->openid]);
    }

    public function testSocialApiBaseOverride(): void
    {
        self::assertSame('', YudaoConfig::parseSocialApiBaseOverride(''));
        self::assertSame('http://127.0.0.1:8080', YudaoConfig::parseSocialApiBaseOverride('http://127.0.0.1:8080/'));
        self::assertSame('http://host.docker.internal:65535', YudaoConfig::parseSocialApiBaseOverride('http://host.docker.internal:65535'));
        foreach (['https://127.0.0.1:1', 'http://localhost:80', 'http://127.0.0.1', 'http://127.0.0.1:0', 'http://127.0.0.1:70000', 'http://127.0.0.1:80/x', 'http://example.com:80'] as $bad) {
            try {
                YudaoConfig::parseSocialApiBaseOverride($bad);
                self::fail('应拒绝：' . $bad);
            } catch (\RuntimeException $e) {
                self::assertStringStartsWith('YUDAO_SOCIAL_API_BASE_OVERRIDE ', $e->getMessage());
            }
        }
    }

    private static function violation(\Closure $build): ?string
    {
        try {
            $build();

            return null;
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);

            return $e->errorMsg;
        }
    }
}
