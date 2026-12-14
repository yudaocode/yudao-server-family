<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * JSON 数字的原文（同 Go json.Number）：保存与回显时不改变写法，取整数时按 fastjson getIntValue 转换。
 */
final readonly class JsonNumber
{
    public function __construct(public string $text) {}
}
