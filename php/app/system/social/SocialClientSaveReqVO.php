<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\common\enums\CommonStatus;
use app\framework\common\enums\UserType;
use app\framework\web\json\JsonBody;
use app\framework\web\Validation;
use app\system\enums\SocialType;
use app\system\social\provider\SocialSource;

final readonly class SocialClientSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'socialType' => 'int',
        'userType' => 'int',
        'clientId' => 'string',
        'clientSecret' => 'string',
        'agentId' => 'string',
        'publicKey' => 'string',
        'status' => 'int',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public int $socialType,
        public int $userType,
        public string $clientId,
        public string $clientSecret,
        public ?string $agentId,
        public ?string $publicKey,
        public int $status,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        $range = static fn(array $values): string => '必须在指定范围 [' . implode(', ', $values) . ']';
        Validation::check($data, [
            'name' => [Validation::notNull('应用名不能为空')],
            'socialType' => [Validation::notNull('社交平台的类型不能为空'), Validation::in(SocialType::ARRAYS, $range(SocialType::ARRAYS))],
            'userType' => [Validation::notNull('用户类型不能为空'), Validation::in(UserType::ARRAYS, $range(UserType::ARRAYS))],
            'clientId' => [Validation::notNull('客户端编号不能为空')],
            'clientSecret' => [Validation::notNull('客户端密钥不能为空')],
            'status' => [Validation::notNull('状态不能为空'), Validation::in(CommonStatus::ARRAYS, $range(CommonStatus::ARRAYS))],
            // @AssertTrue isAgentIdValid、isPublicKeyValid（StrUtil.isEmpty）
            'agentIdValid' => [Validation::assertTrue(
                static fn(array $d): bool => $d['socialType'] !== SocialSource::WeChatEnterprise->value || ($d['agentId'] ?? '') !== '',
                'agentId 不能为空',
            )],
            'publicKeyValid' => [Validation::assertTrue(
                static fn(array $d): bool => $d['socialType'] !== SocialSource::Alipay->value || ($d['publicKey'] ?? '') !== '',
                'publicKey 不能为空',
            )],
        ]);

        return new self(
            $data['id'],
            (string) $data['name'],
            (int) $data['socialType'],
            (int) $data['userType'],
            (string) $data['clientId'],
            (string) $data['clientSecret'],
            $data['agentId'],
            $data['publicKey'],
            (int) $data['status'],
        );
    }
}
