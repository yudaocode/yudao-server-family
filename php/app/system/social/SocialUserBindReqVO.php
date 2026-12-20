<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;
use app\system\enums\SocialType;

// 社交快捷登录的 AuthSocialLoginReqVO 字段与约束相同，共用本类
final readonly class SocialUserBindReqVO
{
    /** 授权码与 state 在提交给平台前限制长度（Java 不限制；表里这两列是 varchar(256)，同 Go）。 */
    public const int AUTH_PARAM_MAX_CHARS = 256;
    public const string AUTH_CODE_TOO_LONG = '授权码长度不能超过 256 个字符';
    public const string AUTH_STATE_TOO_LONG = 'state 长度不能超过 256 个字符';

    private const array TYPES = [
        'type' => 'int',
        'code' => 'string',
        'state' => 'string',
    ];

    public function __construct(
        public int $type,
        public string $code,
        public string $state,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'type' => [
                Validation::notNull('社交平台的类型不能为空'),
                Validation::in(SocialType::ARRAYS, '必须在指定范围 [' . implode(', ', SocialType::ARRAYS) . ']'),
            ],
            'code' => [Validation::notEmpty('授权码不能为空')],
            'state' => [Validation::notEmpty('state 不能为空')],
            // 注解约束都通过后再查长度（同 Go Check）
            'codeLength' => [Validation::assertTrue(static fn(array $d): bool => self::withinMaxChars($d['code']), self::AUTH_CODE_TOO_LONG)],
            'stateLength' => [Validation::assertTrue(static fn(array $d): bool => self::withinMaxChars($d['state']), self::AUTH_STATE_TOO_LONG)],
        ]);

        return new self((int) $data['type'], (string) $data['code'], (string) $data['state']);
    }

    /**
     * 授权码、state 不超过 256 个字符（null 通过）。
     */
    public static function withinMaxChars(mixed $value): bool
    {
        return !is_string($value) || mb_strlen($value, 'UTF-8') <= self::AUTH_PARAM_MAX_CHARS;
    }
}
