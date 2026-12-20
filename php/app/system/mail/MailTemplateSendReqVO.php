<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class MailTemplateSendReqVO
{
    private const array TYPES = [
        'toMails' => 'strings',
        'ccMails' => 'strings',
        'bccMails' => 'strings',
        'templateCode' => 'string',
        'templateParams' => 'map',
    ];

    /**
     * @param list<?string> $toMails
     * @param list<?string> $ccMails
     * @param list<?string> $bccMails
     */
    public function __construct(
        public array $toMails,
        public array $ccMails,
        public array $bccMails,
        public string $templateCode,
        public ?\stdClass $templateParams,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            // @NotEmpty（集合）：null 与空数组违规
            'toMails' => [static fn(mixed $value): bool|string => is_array($value) && $value !== [] ? true : '接收邮箱不能为空'],
            'templateCode' => [Validation::notNull('模板编码不能为空')],
        ]);

        return new self($data['toMails'], $data['ccMails'] ?? [], $data['bccMails'] ?? [], (string) $data['templateCode'], $data['templateParams']);
    }
}
