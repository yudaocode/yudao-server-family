<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\web\json\JsonBody;
use app\framework\web\UrlSpec;
use app\framework\web\Validation;

final readonly class OAuth2ClientSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'clientId' => 'string',
        'secret' => 'string',
        'name' => 'string',
        'logo' => 'string',
        'description' => 'string',
        'status' => 'int',
        'accessTokenValiditySeconds' => 'int',
        'refreshTokenValiditySeconds' => 'int',
        'redirectUris' => 'strings',
        'authorizedGrantTypes' => 'strings',
        'scopes' => 'strings',
        'autoApproveScopes' => 'strings',
        'authorities' => 'strings',
        'resourceIds' => 'strings',
        'additionalInformation' => 'string',
    ];

    /**
     * @param array<string, list<string|null>|null> $lists OAuth2ClientDO::LIST_COLUMNS 的键 → 请求里的列表（null 为未传）
     */
    public function __construct(
        public ?int $id,
        public string $clientId,
        public string $secret,
        public string $name,
        public string $logo,
        public ?string $description,
        public int $status,
        public int $accessTokenValiditySeconds,
        public int $refreshTokenValiditySeconds,
        public array $lists,
        public ?string $additionalInformation,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'clientId' => [Validation::notNull('客户端编号不能为空')],
            'secret' => [Validation::notNull('客户端密钥不能为空')],
            'name' => [Validation::notNull('应用名不能为空')],
            'logo' => [Validation::notNull('应用图标不能为空'), Validation::url('应用图标的地址不正确')],
            'status' => [Validation::notNull('状态不能为空')],
            'accessTokenValiditySeconds' => [Validation::notNull('访问令牌的有效期不能为空')],
            'refreshTokenValiditySeconds' => [Validation::notNull('刷新令牌的有效期不能为空')],
            'redirectUris' => [Validation::notNull('可重定向的 URI 地址不能为空'), self::redirectUriElements()],
            'authorizedGrantTypes' => [Validation::notNull('授权类型不能为空')],
            'additionalInformation' => [Validation::assertTrue(
                static fn(array $data): bool => self::isAdditionalInformationJson($data['additionalInformation']),
                '附加信息必须是 JSON 格式',
            )],
        ]);
        $lists = [];
        foreach (array_keys(OAuth2ClientDO::LIST_COLUMNS) as $field) {
            $lists[$field] = $data[$field];
        }

        return new self(
            $data['id'],
            (string) $data['clientId'],
            (string) $data['secret'],
            (string) $data['name'],
            (string) $data['logo'],
            $data['description'],
            (int) $data['status'],
            (int) $data['accessTokenValiditySeconds'],
            (int) $data['refreshTokenValiditySeconds'],
            $lists,
            $data['additionalInformation'],
        );
    }

    /**
     * `List<@NotEmpty @URL String>`：成员为 null 或空串报「重定向的 URI 不能为空」，不能按 java.net.URL 解析报格式不正确。
     */
    private static function redirectUriElements(): \Closure
    {
        return static function (mixed $value): bool|string {
            foreach (is_array($value) ? $value : [] as $uri) {
                if ($uri === null || $uri === '') {
                    return '重定向的 URI 不能为空';
                }
                if (!UrlSpec::isValid((string) $uri)) {
                    return '重定向的 URI 格式不正确';
                }
            }

            return true;
        };
    }

    /**
     * @AssertTrue isAdditionalInformationJson：StrUtil.isEmpty 或 JsonUtils.isJson（hutool JSONUtil.isTypeJSON：StrUtil.trim
     * 后首尾是 `{}` 或 `[]`，只看首尾字符、不解析内容，空白串为 false）。
     */
    public static function isAdditionalInformationJson(mixed $value): bool
    {
        if ($value === null || $value === '') {
            return true;
        }
        $blank = '[\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Zs}\p{Zl}\p{Zp}\x{FEFF}\x{202A}\x{0000}\x{3164}\x{2800}\x{200C}\x{180E}]';
        $trimmed = preg_replace('/^' . $blank . '+|' . $blank . '+\z/u', '', (string) $value) ?? (string) $value;
        if ($trimmed === '') {
            return false;
        }
        $first = $trimmed[0];
        $last = $trimmed[strlen($trimmed) - 1];

        return ($first === '{' && $last === '}') || ($first === '[' && $last === ']');
    }
}
