<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\exception\ServiceException;

/**
 * `@RequestBody` JSON 的读取与按字段类型的标量转换（Jackson 2.21.4 默认行为，php/AGENTS.md 第 4 节）。
 *
 * 已实现的规则（与 Go `web.DecodeJSON` 已实跑的子集一致）：
 * - 开头的 UTF-8 BOM 跳过；空请求体与 `null`：「请求参数类型错误: request body 缺失」；只有 JSON 空白：
 *   「请求参数类型错误」；根值不是对象：「请求参数类型错误」；语法错误按系统异常。
 * - string：数字、布尔转成文本（数字保留原文的写法由 json_decode 决定，见「与 Java 的差异」）；对象、数组报
 *   「请求参数类型错误:字段」。
 * - 超出 64 位的 JSON 整数字面量记为 JsonBigInteger（json_decode 会把它变成浮点）：int / long 字段按系统异常（Jackson
 *   数值越界），string 字段取原文的数字。
 * - int / long：字符串按 Java String#trim 后，空串与 `null` 为 null，否则按十进制解析（可带一个正负号，只认 ASCII
 *   数字），不合法报「请求参数类型错误:去空白后的原值」；JSON 整数越界、小数越界按系统异常，小数在范围内向零截断；
 *   布尔、对象、数组报「请求参数类型错误:字段」。
 * - bool：整数非 0 为 true，小数报「请求参数类型错误:字段」；字符串 trim 后只认 true/True/TRUE、false/False/FALSE。
 * - 同名成员最后一个生效；未知成员忽略。
 */
final class JsonBody
{
    /** 请求体上限：32 MiB（Rust、Go 的全局上限）。 */
    public const int MAX_BYTES = 32 * 1024 * 1024;

    private const int INT_MIN = -2147483648;
    private const int INT_MAX = 2147483647;

    /**
     * 校验 Content-Type 并解析请求体为对象（stdClass）。
     */
    public static function decode(string $contentType, string $body): \stdClass
    {
        if (!self::isJson($contentType)) {
            $shown = $contentType === '' ? 'application/octet-stream' : $contentType;

            throw ServiceException::raw(400, "请求类型不正确:Content-Type '" . $shown . "' is not supported");
        }
        if (strlen($body) > self::MAX_BYTES) {
            throw ServiceException::raw(400, '请求体过大，请调整后重试');
        }
        if (str_starts_with($body, "\xEF\xBB\xBF")) {
            $body = substr($body, 3);
        }
        if ($body === '') {
            throw ServiceException::typeMismatch(' request body 缺失');
        }
        if (trim($body, " \t\r\n") === '') {
            throw ServiceException::typeMismatch();
        }
        try {
            $value = json_decode($body, false, 1001, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            throw new \RuntimeException('请求体不是合法的 JSON', 0, $e);
        }
        if ($value === null) {
            throw ServiceException::typeMismatch(' request body 缺失');
        }
        if (!$value instanceof \stdClass) {
            throw ServiceException::typeMismatch();
        }
        if (preg_match('/\d{19}/', $body) === 1) {
            $exact = json_decode($body, false, 1001, JSON_THROW_ON_ERROR | JSON_BIGINT_AS_STRING);
            $value = self::markBigIntegers($value, $exact);
            assert($value instanceof \stdClass);
        }

        return $value;
    }

    /**
     * 对照两次解析：普通解析得到浮点、按 JSON_BIGINT_AS_STRING 解析得到数字串的位置，是超出 64 位的整数字面量。
     */
    private static function markBigIntegers(mixed $plain, mixed $exact): mixed
    {
        if (is_float($plain) && is_string($exact)) {
            return new JsonBigInteger($exact);
        }
        if ($plain instanceof \stdClass && $exact instanceof \stdClass) {
            foreach (get_object_vars($plain) as $name => $item) {
                $plain->{$name} = self::markBigIntegers($item, $exact->{$name} ?? null);
            }

            return $plain;
        }
        if (is_array($plain) && is_array($exact)) {
            foreach ($plain as $index => $item) {
                $plain[$index] = self::markBigIntegers($item, $exact[$index] ?? null);
            }
        }

        return $plain;
    }

    /**
     * Spring 支持的 JSON 媒体类型：application/json 与 application/*+json（不区分大小写，忽略参数）。
     */
    public static function isJson(string $contentType): bool
    {
        $type = strtolower(trim(explode(';', $contentType, 2)[0]));

        return $type === 'application/json' || (str_starts_with($type, 'application/') && str_ends_with($type, '+json'));
    }

    /**
     * 按字段类型取值，没有的字段为 null。类型：string、int、long、bool、raw（原样保留）。
     *
     * @param array<string, string> $types 字段名 → 类型，按 DTO 的字段声明顺序
     * @return array<string, mixed>
     */
    public static function bind(\stdClass $object, array $types): array
    {
        $result = [];
        foreach ($types as $name => $type) {
            $result[$name] = property_exists($object, $name) ? self::convert($name, $type, $object->{$name}) : null;
        }

        return $result;
    }

    public static function convert(string $field, string $type, mixed $value): mixed
    {
        if ($value === null) {
            return null;
        }

        return match ($type) {
            'string' => self::toString($field, $value),
            'int' => self::toInteger($field, $value, self::INT_MIN, self::INT_MAX),
            'long' => self::toInteger($field, $value, PHP_INT_MIN, PHP_INT_MAX),
            'bool' => self::toBool($field, $value),
            'raw' => $value,
            default => throw new \LogicException('未知的字段类型：' . $type),
        };
    }

    private static function toString(string $field, mixed $value): string
    {
        return match (true) {
            $value instanceof JsonBigInteger => $value->digits,
            is_string($value) => $value,
            is_bool($value) => $value ? 'true' : 'false',
            is_int($value) => (string) $value,
            is_float($value) => self::floatText($value),
            default => throw ServiceException::typeMismatch($field),
        };
    }

    private static function floatText(float $value): string
    {
        return json_encode($value, JSON_PRESERVE_ZERO_FRACTION | JSON_THROW_ON_ERROR);
    }

    private static function toInteger(string $field, mixed $value, int $min, int $max): ?int
    {
        if ($value instanceof JsonBigInteger) {
            throw new \RuntimeException('整数超出 ' . $field . ' 的范围');
        }
        if (is_int($value)) {
            if ($value < $min || $value > $max) {
                throw new \RuntimeException('整数超出 ' . $field . ' 的范围');
            }

            return $value;
        }
        if (is_float($value)) {
            // 先用未截断的值比较范围，在范围内再向零截断；Long 收到 2^63（9223372036854775807.0）取最大值
            $twoPow63 = 9.2233720368547758E18;
            if ($max === PHP_INT_MAX) {
                if ($value === $twoPow63) {
                    return PHP_INT_MAX;
                }
                $inRange = $value >= -$twoPow63 && $value < $twoPow63;
            } else {
                $inRange = $value >= $min && $value <= $max;
            }
            if (!is_finite($value) || !$inRange) {
                throw new \RuntimeException('数值超出 ' . $field . ' 的范围');
            }

            return (int) $value;
        }
        if (is_string($value)) {
            $trimmed = self::javaTrim($value);
            if ($trimmed === '' || $trimmed === 'null') {
                return null;
            }
            if (preg_match('/^[+-]?[0-9]+$/', $trimmed) !== 1) {
                throw ServiceException::typeMismatch($trimmed);
            }
            $number = filter_var($trimmed, FILTER_VALIDATE_INT, ['options' => ['min_range' => $min, 'max_range' => $max]]);
            if ($number === false) {
                // 前导零（filter_var 不接受）或越界
                $digits = ltrim(ltrim($trimmed, '+-'), '0');
                $normalized = (str_starts_with($trimmed, '-') ? '-' : '') . ($digits === '' ? '0' : $digits);
                $number = filter_var($normalized, FILTER_VALIDATE_INT, ['options' => ['min_range' => $min, 'max_range' => $max]]);
                if ($number === false) {
                    throw ServiceException::typeMismatch($trimmed);
                }
            }

            return $number;
        }

        throw ServiceException::typeMismatch($field);
    }

    private static function toBool(string $field, mixed $value): ?bool
    {
        if (is_bool($value)) {
            return $value;
        }
        if (is_int($value)) {
            return $value !== 0;
        }
        if ($value instanceof JsonBigInteger) {
            return true;
        }
        if (is_string($value)) {
            $trimmed = self::javaTrim($value);
            if ($trimmed === '' || $trimmed === 'null') {
                return null;
            }

            return match ($trimmed) {
                'true', 'True', 'TRUE' => true,
                'false', 'False', 'FALSE' => false,
                default => throw ServiceException::typeMismatch($trimmed),
            };
        }

        throw ServiceException::typeMismatch($field);
    }

    /**
     * Java String#trim：去掉首尾不大于 U+0020 的字符。
     */
    public static function javaTrim(string $value): string
    {
        return trim($value, "\x00..\x20");
    }
}
