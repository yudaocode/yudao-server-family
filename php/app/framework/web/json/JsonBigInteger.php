<?php

declare(strict_types=1);

namespace app\framework\web\json;

/**
 * 请求体里超出 64 位有符号整数的 JSON 整数字面量（原文的数字，可带负号）。见 JsonBody。
 */
final readonly class JsonBigInteger
{
    public function __construct(public string $digits) {}
}
