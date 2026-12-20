<?php

declare(strict_types=1);

namespace app\framework\web\json;

/**
 * 响应里原样输出的一段 JSON 文本（调用方保证是合法的单个 JSON 值），用于按 Jackson 写法逐字输出的字段，
 * 例如 `Map<String, Object>` 里的 Double（`1.0E7`）与 Jackson 的字符串转义。由 Json::encode 嵌入。
 */
final readonly class RawJson
{
    public function __construct(public string $json) {}
}
