<?php

declare(strict_types=1);

namespace app\system\notify;

/**
 * JSON 数字在输入里的原文（Jackson StringDeserializer 读数字时取 getText），见 NotifyJson::decodeParams。
 */
final readonly class JsonNumberText
{
    public function __construct(public string $text) {}
}
