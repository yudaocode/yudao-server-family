<?php

declare(strict_types=1);

namespace app\framework\web\json;

/**
 * 按 Java yudao ObjectMapper 的线格式序列化响应（根规范第 4 节）：
 *
 * - 整数是 64 位：严格落在 ±9007199254740991 之间输出数字，等于边界或超出时输出字符串（NumberSerializer）；
 * - 时间（DateTimeInterface）输出毫秒时间戳，时区随对象（由显式配置的时区构造）；
 * - 关联数组输出对象、列表输出数组；空映射由调用方用 \stdClass 表示，输出 {}；
 * - null 照常输出，中文与斜杠不转义，编码失败抛异常。
 */
final class Json
{
    public const int MAX_SAFE_INTEGER = 9007199254740991;

    public static function encode(mixed $value): string
    {
        $raws = [];
        $marker = bin2hex(random_bytes(8));
        $json = json_encode(
            self::normalize($value, $raws, $marker),
            JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION | JSON_THROW_ON_ERROR,
        );
        if ($raws === []) {
            return $json;
        }
        // RawJson 先占位成带随机标记的字符串，编码后整体换回原文
        $replaced = preg_replace_callback(
            '/"\x{E000}' . $marker . ':(\d+)\x{E000}"/u',
            static fn(array $match): string => $raws[(int) $match[1]] ?? throw new \LogicException('原样 JSON 的占位编号不存在'),
            $json,
        );
        if ($replaced === null) {
            throw new \RuntimeException('嵌入原样 JSON 失败');
        }

        return $replaced;
    }

    /**
     * 把响应值转换成 json_encode 能直接输出的结构。RawJson 换成占位字符串并把原文收进 raws（只在 encode 里用到）；
     * 不传 raws 时按原文解码后的值输出。
     *
     * @param list<string>|null $raws
     */
    public static function normalize(mixed $value, ?array &$raws = null, string $marker = ''): mixed
    {
        if ($value instanceof RawJson) {
            if ($raws === null) {
                return json_decode($value->json, false, 512, JSON_THROW_ON_ERROR);
            }
            $raws[] = $value->json;

            return "\u{E000}" . $marker . ':' . (count($raws) - 1) . "\u{E000}";
        }
        if (is_int($value)) {
            return ($value > -self::MAX_SAFE_INTEGER && $value < self::MAX_SAFE_INTEGER) ? $value : (string) $value;
        }
        if ($value instanceof \DateTimeInterface) {
            return self::epochMillis($value);
        }
        if ($value instanceof \JsonSerializable) {
            return self::normalize($value->jsonSerialize(), $raws, $marker);
        }
        if ($value instanceof \stdClass) {
            $result = new \stdClass();
            foreach (get_object_vars($value) as $key => $item) {
                $result->{$key} = self::normalize($item, $raws, $marker);
            }

            return $result;
        }
        if (is_array($value)) {
            $result = [];
            foreach ($value as $key => $item) {
                $result[$key] = self::normalize($item, $raws, $marker);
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
