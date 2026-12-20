<?php

declare(strict_types=1);

namespace tests\Unit\system\oauth2;

use app\framework\common\exception\ServiceException;
use app\framework\web\json\JsonBody;
use app\system\notify\NotifyJson;
use app\system\oauth2\OAuth2ClientDO;
use app\system\oauth2\OAuth2ClientSaveReqVO;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * OAuth2ClientSaveReqVO 的校验（文案取自 Java VO）与列表列的 JacksonTypeHandler 读写。
 */
final class OAuth2ClientSaveReqVOTest extends TestCase
{
    /**
     * @param array<string, mixed> $overrides
     * @return array<string, mixed>
     */
    private static function body(array $overrides = []): array
    {
        return [
            'clientId' => 'c1', 'secret' => 's1', 'name' => 'n', 'logo' => 'https://a.example.com/l.png', 'status' => 0,
            'accessTokenValiditySeconds' => 1800, 'refreshTokenValiditySeconds' => 43200,
            'redirectUris' => ['https://a.example.com/cb'], 'authorizedGrantTypes' => ['password'],
            'additionalInformation' => '{"a":1}', ...$overrides,
        ];
    }

    /**
     * @param array<string, mixed> $body
     */
    private static function bind(array $body): OAuth2ClientSaveReqVO
    {
        return OAuth2ClientSaveReqVO::fromJson(JsonBody::decode('application/json', json_encode($body, JSON_THROW_ON_ERROR)));
    }

    /**
     * @return iterable<string, array{array<string, mixed>, string}>
     */
    public static function invalidCases(): iterable
    {
        yield 'clientId' => [['clientId' => null], '客户端编号不能为空'];
        yield 'secret' => [['secret' => null], '客户端密钥不能为空'];
        yield 'logo null' => [['logo' => null], '应用图标不能为空'];
        yield 'logo url' => [['logo' => 'not a url'], '应用图标的地址不正确'];
        yield 'redirectUris null' => [['redirectUris' => null], '可重定向的 URI 地址不能为空'];
        yield 'redirectUri empty' => [['redirectUris' => ['']], '重定向的 URI 不能为空'];
        yield 'redirectUri null' => [['redirectUris' => ['https://a.example.com', null]], '重定向的 URI 不能为空'];
        yield 'redirectUri url' => [['redirectUris' => ['x']], '重定向的 URI 格式不正确'];
        yield 'grantTypes' => [['authorizedGrantTypes' => null], '授权类型不能为空'];
        yield 'refresh validity' => [['refreshTokenValiditySeconds' => null], '刷新令牌的有效期不能为空'];
        yield 'additional abc' => [['additionalInformation' => 'abc'], '附加信息必须是 JSON 格式'];
        yield 'additional half' => [['additionalInformation' => ' {x '], '附加信息必须是 JSON 格式'];
        yield 'additional blank' => [['additionalInformation' => "\u{3000} "], '附加信息必须是 JSON 格式'];
        yield 'additional single' => [['additionalInformation' => '{'], '附加信息必须是 JSON 格式'];
    }

    /**
     * @param array<string, mixed> $overrides
     */
    #[DataProvider('invalidCases')]
    public function testValidation(array $overrides, string $message): void
    {
        $this->expectExceptionObject(ServiceException::invalidParam($message));
        self::bind(self::body($overrides));
    }

    public function testAdditionalInformationIsTypeJson(): void
    {
        // hutool JSONUtil.isTypeJSON：StrUtil.trim 后只看首尾字符
        foreach ([null, '', ' [x] ', '{not json}', "\u{200C}{}\u{FEFF}", '[]'] as $value) {
            self::assertTrue(OAuth2ClientSaveReqVO::isAdditionalInformationJson($value), var_export($value, true));
        }
        foreach (['{]', "\u{200B}{}", '"{}"'] as $value) {
            self::assertFalse(OAuth2ClientSaveReqVO::isAdditionalInformationJson($value), $value);
        }
    }

    public function testListsAndJacksonColumns(): void
    {
        $req = self::bind(self::body(['scopes' => ['a', null, 'b'], 'authorities' => [], 'resourceIds' => null, 'autoApproveScopes' => [1, true]]));
        self::assertSame(['a', null, 'b'], $req->lists['scopes']);
        self::assertSame([], $req->lists['authorities']);
        self::assertNull($req->lists['resourceIds']);
        self::assertSame(['1', 'true'], $req->lists['autoApproveScopes']);
        self::assertSame('["a",null,"b"]', NotifyJson::encodeParams(['a', null, 'b']));
        self::assertSame('[]', NotifyJson::encodeParams([]));

        $row = [
            'id' => 7, 'client_id' => 'c', 'secret' => 's', 'name' => 'n', 'logo' => 'l', 'description' => null, 'status' => 1,
            'access_token_validity_seconds' => 1, 'refresh_token_validity_seconds' => 2, 'redirect_uris' => '["u"]',
            'authorized_grant_types' => '["password"]', 'scopes' => null, 'auto_approve_scopes' => ' ',
            'authorities' => '[1,true,null,"x"]', 'resource_ids' => '[]', 'additional_information' => null,
            'create_time' => '2026-12-08 10:00:00',
        ];
        $resp = OAuth2ClientDO::fromRow($row, new \DateTimeZone('Asia/Shanghai'))->toRespVO();
        self::assertSame([
            'id', 'clientId', 'secret', 'name', 'logo', 'description', 'status', 'accessTokenValiditySeconds',
            'refreshTokenValiditySeconds', 'redirectUris', 'authorizedGrantTypes', 'scopes', 'autoApproveScopes', 'authorities',
            'resourceIds', 'additionalInformation', 'createTime',
        ], array_keys($resp));
        self::assertSame(['1', 'true', null, 'x'], $resp['authorities']);
        self::assertNull($resp['scopes']);
        self::assertNull($resp['autoApproveScopes']);
        self::assertSame([], $resp['resourceIds']);
    }
}
