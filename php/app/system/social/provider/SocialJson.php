<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 社交平台响应与原始数据的 JSON 读写（同 Go social/provider 的 marshal、unmarshal 与 fastjson 取值）。
 *
 * - 解析：对象为 JsonObject，数组为 list，数字保留原文（JsonNumber），值之后只允许空白；嵌套超过 512 层、字符串不是合法
 *   UTF-8 或含单独的代理码元时按不合法处理。
 * - 输出：紧凑格式，对象的键按字节序排列（同 Go map 序列化），不转义 `<`、`>`、`&` 与 `/`。
 */
final class SocialJson
{
    private const int MAX_DEPTH = 512;

    private const string STRING_TOKEN = '/"(?:[^"\\\\\x00-\x1F]++|\\\\(?:["\\\\\/bfnrt]|u[0-9a-fA-F]{4}))*+"/A';

    private const string NUMBER_TOKEN = '/-?(?:0|[1-9][0-9]*+)(?:\.[0-9]++)?(?:[eE][+-]?[0-9]++)?/A';

    /**
     * @throws \UnexpectedValueException 不是合法的 JSON
     */
    public static function decode(string $text): mixed
    {
        $pos = 0;
        $value = self::parseValue($text, $pos, 0);
        $pos += strspn($text, " \t\r\n", $pos);
        if ($pos !== strlen($text)) {
            throw new \UnexpectedValueException('JSON 值之后有多余内容');
        }

        return $value;
    }

    public static function encode(mixed $value): string
    {
        return match (true) {
            $value === null => 'null',
            $value === true => 'true',
            $value === false => 'false',
            is_int($value) => (string) $value,
            is_string($value) => json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR),
            $value instanceof JsonNumber => $value->text,
            $value instanceof JsonObject => self::encodeObject($value),
            is_array($value) => '[' . implode(',', array_map(self::encode(...), $value)) . ']',
            default => throw new \InvalidArgumentException('不支持的 JSON 值类型：' . get_debug_type($value)),
        };
    }

    /**
     * fastjson getString：字符串原样，布尔与数字转文本，对象与数组序列化，null、缺失为 null。
     */
    public static function getString(JsonObject $object, string $key): ?string
    {
        $value = $object->get($key);

        return match (true) {
            $value === null => null,
            is_string($value) => $value,
            is_bool($value) => $value ? 'true' : 'false',
            $value instanceof JsonNumber => $value->text,
            default => self::encode($value),
        };
    }

    /**
     * fastjson getIntValue（同 Go getInt）：整数取 int64 后截成 int32，小数与指数取整数部分（超出 int64 时饱和），数字文本按
     * 十进制 int32 解析，其它为 0。
     */
    public static function getInt(JsonObject $object, string $key): int
    {
        $value = $object->get($key);
        if ($value instanceof JsonNumber) {
            // 整数写法（JSON 不允许前导零）且在 int64 范围内：原样转回同一文本
            $wide = (int) $value->text;
            if ((string) $wide === $value->text || $value->text === '-0') {
                return self::wrap32($wide);
            }
            $float = (float) $value->text;
            if (is_infinite($float) || is_nan($float)) {
                return 0;
            }
            $wide = match (true) {
                $float >= 9.223372036854775807E18 => PHP_INT_MAX,
                $float <= -9.223372036854775808E18 => PHP_INT_MIN,
                default => (int) $float,
            };

            return self::wrap32($wide);
        }
        if (is_string($value)) {
            // strings.TrimSpace（unicode.IsSpace）后按 strconv.ParseInt(s, 10, 32)：可带正负号与前导零，超出 int32 为错误
            $space = '[\t\n\v\f\r \x{85}\x{A0}\x{1680}\x{2000}-\x{200A}\x{2028}\x{2029}\x{202F}\x{205F}\x{3000}]';
            $trimmed = preg_replace('/^' . $space . '+|' . $space . '+$/Du', '', $value);
            if ($trimmed !== null && preg_match('/^([+-]?)0*([0-9]{1,10})$/D', $trimmed, $matches) === 1) {
                $parsed = (int) ($matches[1] === '-' ? '-' . $matches[2] : $matches[2]);
                if ($parsed >= -2147483648 && $parsed <= 2147483647) {
                    return $parsed;
                }
            }
        }

        return 0;
    }

    private static function wrap32(int $value): int
    {
        $value &= 0xFFFFFFFF;

        return $value >= 0x80000000 ? $value - 0x100000000 : $value;
    }

    private static function encodeObject(JsonObject $object): string
    {
        $keys = array_map(static fn(int|string $key): string => (string) $key, array_keys($object->entries));
        sort($keys, SORT_STRING);
        $parts = [];
        foreach ($keys as $key) {
            $parts[] = self::encode($key) . ':' . self::encode($object->entries[$key]);
        }

        return '{' . implode(',', $parts) . '}';
    }

    private static function parseValue(string $text, int &$pos, int $depth): mixed
    {
        if ($depth > self::MAX_DEPTH) {
            throw new \UnexpectedValueException('JSON 嵌套过深');
        }
        $pos += strspn($text, " \t\r\n", $pos);
        $char = $text[$pos] ?? '';
        switch ($char) {
            case '{':
                $pos++;
                $object = new JsonObject();
                $pos += strspn($text, " \t\r\n", $pos);
                if (($text[$pos] ?? '') === '}') {
                    $pos++;

                    return $object;
                }
                while (true) {
                    $pos += strspn($text, " \t\r\n", $pos);
                    $key = self::parseString($text, $pos);
                    $pos += strspn($text, " \t\r\n", $pos);
                    if (($text[$pos] ?? '') !== ':') {
                        throw new \UnexpectedValueException('JSON 对象缺少冒号');
                    }
                    $pos++;
                    $object->entries[$key] = self::parseValue($text, $pos, $depth + 1);
                    $pos += strspn($text, " \t\r\n", $pos);
                    $next = $text[$pos] ?? '';
                    $pos++;
                    if ($next === '}') {
                        return $object;
                    }
                    if ($next !== ',') {
                        throw new \UnexpectedValueException('JSON 对象缺少逗号');
                    }
                }
                // no break：循环只经 return 或异常退出
            case '[':
                $pos++;
                $list = [];
                $pos += strspn($text, " \t\r\n", $pos);
                if (($text[$pos] ?? '') === ']') {
                    $pos++;

                    return $list;
                }
                while (true) {
                    $list[] = self::parseValue($text, $pos, $depth + 1);
                    $pos += strspn($text, " \t\r\n", $pos);
                    $next = $text[$pos] ?? '';
                    $pos++;
                    if ($next === ']') {
                        return $list;
                    }
                    if ($next !== ',') {
                        throw new \UnexpectedValueException('JSON 数组缺少逗号');
                    }
                }
                // no break
            case '"':
                return self::parseString($text, $pos);
            case 't':
                return self::literal($text, $pos, 'true', true);
            case 'f':
                return self::literal($text, $pos, 'false', false);
            case 'n':
                return self::literal($text, $pos, 'null', null);
        }
        if (preg_match(self::NUMBER_TOKEN, $text, $matches, 0, $pos) !== 1) {
            throw new \UnexpectedValueException('不是合法的 JSON 值');
        }
        $pos += strlen($matches[0]);

        return new JsonNumber($matches[0]);
    }

    private static function literal(string $text, int &$pos, string $word, ?bool $value): ?bool
    {
        if (substr_compare($text, $word, $pos, strlen($word)) !== 0) {
            throw new \UnexpectedValueException('不是合法的 JSON 字面量');
        }
        $pos += strlen($word);

        return $value;
    }

    private static function parseString(string $text, int &$pos): string
    {
        if (preg_match(self::STRING_TOKEN, $text, $matches, 0, $pos) !== 1) {
            throw new \UnexpectedValueException('不是合法的 JSON 字符串');
        }
        $pos += strlen($matches[0]);
        $value = json_decode($matches[0]);
        if (!is_string($value)) {
            throw new \UnexpectedValueException('JSON 字符串不是合法的 UTF-8');
        }

        return $value;
    }
}
