<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;
use app\system\sms\SmsConstants;

final readonly class AuthSmsSendReqVO
{
    private const array TYPES = [
        'captchaVerification' => 'string',
        'mobile' => 'string',
        'scene' => 'int',
    ];

    public function __construct(
        public ?string $captchaVerification,
        public string $mobile,
        public int $scene,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        $scenes = array_keys(SmsConstants::SCENE_TEMPLATE_CODES);
        Validation::check($data, [
            'mobile' => [
                Validation::notEmpty('手机号不能为空'),
                Validation::mobile('手机号格式不正确'),
            ],
            'scene' => [
                Validation::notNull('发送场景不能为空'),
                Validation::in($scenes, '必须在指定范围 [' . implode(', ', $scenes) . ']'),
            ],
        ]);

        return new self($data['captchaVerification'], (string) $data['mobile'], (int) $data['scene']);
    }
}
