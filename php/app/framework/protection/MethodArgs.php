<?php

declare(strict_types=1);

namespace app\framework\protection;

use app\framework\web\binding\UploadedFile;
use app\framework\web\HttpRequest;

/**
 * 方法参数拼接，对应 Java StrUtils#joinMethodArgs：用 `,` 连接各实参的字符串形式，null 为空串，
 * 请求、上传文件这类无法稳定序列化的参数为空串（Java 排除 ServletRequest、ServletResponse、MultipartFile）。
 *
 * 其余取值尽量贴近 Java toString：布尔为 true、false，浮点整数值带 `.0`，列表为 `[a, b]`，映射为 `{k=v, k2=v2}`。
 * 其它对象有 __toString 时用它，否则用公开属性的 JSON，保证同一参数在不同请求里得到同一个 Key。
 */
final class MethodArgs
{
    /**
     * @param list<mixed> $args
     */
    public static function join(array $args): string
    {
        return implode(',', array_map(self::item(...), $args));
    }

    private static function item(mixed $value): string
    {
        if ($value === null || $value instanceof HttpRequest || $value instanceof UploadedFile) {
            return '';
        }

        return self::stringify($value);
    }

    private static function stringify(mixed $value): string
    {
        if ($value === null) {
            return 'null';
        }
        if (is_bool($value)) {
            return $value ? 'true' : 'false';
        }
        if (is_int($value) || is_string($value)) {
            return (string) $value;
        }
        if (is_float($value)) {
            return is_finite($value) && floor($value) === $value && abs($value) < 1e7
                ? number_format($value, 1, '.', '')
                : (string) $value;
        }
        if (is_array($value)) {
            $parts = [];
            if (array_is_list($value)) {
                foreach ($value as $element) {
                    $parts[] = self::stringify($element);
                }

                return '[' . implode(', ', $parts) . ']';
            }
            foreach ($value as $key => $element) {
                $parts[] = $key . '=' . self::stringify($element);
            }

            return '{' . implode(', ', $parts) . '}';
        }
        if ($value instanceof \BackedEnum) {
            return (string) $value->value;
        }
        if ($value instanceof \UnitEnum) {
            return $value->name;
        }
        if ($value instanceof \Stringable) {
            return (string) $value;
        }
        if (is_object($value)) {
            $json = json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PARTIAL_OUTPUT_ON_ERROR);

            return $value::class . ($json === false ? '' : $json);
        }

        return '';
    }
}
