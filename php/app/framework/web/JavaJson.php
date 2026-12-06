<?php

declare(strict_types=1);

namespace app\framework\web;

/**
 * 按 Java yudao ObjectMapper 的线格式序列化响应（根规范第 4 节）：
 *
 * - 整数是 64 位：严格落在 ±9007199254740991 之间输出数字，等于边界或超出时输出字符串（NumberSerializer）；
 * - 时间（DateTimeInterface）输出毫秒时间戳，时区随对象（由显式配置的时区构造）；
 * - 关联数组输出对象、列表输出数组；空映射由调用方用 \stdClass 表示，输出 {}；
 * - null 照常输出，中文与斜杠不转义，编码失败抛异常。
 */
final class JavaJson
{
    public const int MAX_SAFE_INTEGER = 9007199254740991;

    public static function encode(mixed $value): string
    {
        return json_encode(
            self::normalize($value),
            JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION | JSON_THROW_ON_ERROR,
        );
    }

    /**
     * 把响应值转换成 json_encode 能直接输出的结构。
     */
    public static function normalize(mixed $value): mixed
    {
        if (is_int($value)) {
            return ($value > -self::MAX_SAFE_INTEGER && $value < self::MAX_SAFE_INTEGER) ? $value : (string) $value;
        }
        if ($value instanceof \DateTimeInterface) {
            return self::epochMillis($value);
        }
        if ($value instanceof \JsonSerializable) {
            return self::normalize($value->jsonSerialize());
        }
        if ($value instanceof \stdClass) {
            $result = new \stdClass();
            foreach (get_object_vars($value) as $key => $item) {
                $result->{$key} = self::normalize($item);
            }

            return $result;
        }
        if (is_array($value)) {
            $result = [];
            foreach ($value as $key => $item) {
                $result[$key] = self::normalize($item);
            }

            return $result;
        }

        return $value;
    }

    public static function epochMillis(\DateTimeInterface $time): int
    {
        return intdiv((int) $time->format('Uu'), 1000);
    }
}
