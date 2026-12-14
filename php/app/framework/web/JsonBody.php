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
 * - 同名成员最后一个生效；未知成员忽略；根对象（数组）之后的内容不解析（firstRootValue）。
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
        $body = self::firstRootValue($body);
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
     * Jackson 只读根值（Spring 的 ObjectMapper 没有开 FAIL_ON_TRAILING_TOKENS），其后的内容不解析：根值是对象或数组时，按
     * 括号与字符串配对截到第一个完整的根值（同 Go `json.Decoder#Decode`）；没有配对完整、或根值是标量时原样返回，由
     * json_decode 判定。
     */
    public static function firstRootValue(string $body): string
    {
        $length = strlen($body);
        $start = strspn($body, " \t\r\n");
        if ($start >= $length || ($body[$start] !== '{' && $body[$start] !== '[')) {
            return $body;
        }
        $depth = 0;
        for ($i = $start; $i < $length; $i++) {
            $char = $body[$i];
            if ($char === '"') {
                // 跳过字符串：反斜杠转义下一个字节
                for ($i++; $i < $length && $body[$i] !== '"'; $i++) {
                    if ($body[$i] === '\\') {
                        $i++;
                    }
                }
                continue;
            }
            if ($char === '{' || $char === '[') {
                $depth++;
            } elseif ($char === '}' || $char === ']') {
                $depth--;
                if ($depth === 0) {
                    return substr($body, 0, $i + 1);
                }
            }
        }

        return $body;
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
     * 按字段类型取值，没有的字段为 null。类型：string、int、long、bool、longs（LongList）、strings（list<string>）、
     * datetime（LocalDateTime）、raw（原样保留）。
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
            'longs' => self::toLongList($field, $value),
            'strings' => self::toStringList($field, $value),
            'datetime' => self::toDateTime($field, $value),
            'raw' => $value,
            'map' => self::toMap($field, $value),
            default => throw new \LogicException('未知的字段类型：' . $type),
        };
    }

    /**
     * `Map<String, Object>`：JSON 对象原样保留（键的顺序、同名成员最后一个生效）。其它值按 Jackson 2.21.4 MapDeserializer
     * （Go 实跑 output/go/notify-probe）：空串与只含不大于 U+0020 字符的字符串按空串强制转换失败，报「请求参数类型错误:」；
     * 其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。
     */
    private static function toMap(string $field, mixed $value): \stdClass
    {
        if ($value instanceof \stdClass) {
            return $value;
        }
        if (is_string($value) && preg_match('/[^\x00-\x20]/', $value) !== 1) {
            throw ServiceException::raw(400, '请求参数类型错误:');
        }

        throw ServiceException::typeMismatch($field);
    }

    /**
     * `Set<Long>` / `List<Long>`：JSON 数组，成员按 Long 转换（数字、数字字符串）；null、空串成员是 null 成员（Jackson
     * 对包装类型的默认处理），记录在 LongList 里由调用方按接口处理。不是数组时按类型错误（没有开启
     * ACCEPT_SINGLE_VALUE_AS_ARRAY）。
     */
    private static function toLongList(string $field, mixed $value): LongList
    {
        if (!is_array($value)) {
            throw ServiceException::typeMismatch($field);
        }
        $values = [];
        $nullAt = -1;
        foreach ($value as $item) {
            $converted = $item === null ? null : self::toInteger($field, $item, PHP_INT_MIN, PHP_INT_MAX);
            if ($converted === null) {
                if ($nullAt < 0) {
                    $nullAt = count($values);
                }
                continue;
            }
            $values[] = $converted;
        }

        return new LongList($values, $nullAt);
    }

    /**
     * `List<String>`：JSON 数组，成员按 string 转换；null 成员保持 null（Jackson StringCollectionDeserializer），与空串
     * 区分，由调用方按 Java 的后续处理（如 CollUtil.join 写成文本 `null`）。不是数组时按类型错误。
     *
     * @return list<string|null>
     */
    private static function toStringList(string $field, mixed $value): array
    {
        if (!is_array($value)) {
            throw ServiceException::typeMismatch($field);
        }

        return array_values(array_map(static fn(mixed $item): ?string => $item === null ? null : self::toString($field, $item), $value));
    }

    /**
     * `LocalDateTime`（yudao TimestampLocalDateTimeDeserializer）：取 JSON 值的文本，Hutool StrUtil.isBlank（含全角空格等
     * Unicode 空白）时是 null（由 @NotNull 报 400）；否则 Java String#trim 后，整数串按毫秒时间戳；含大写 `T`（文本里
     * 任意位置）按 ISO_DATE_TIME（parseIsoDateTime）；其余按常见日期格式（Hutool DateUtil.parse 的子集）。按系统时区（容器启动时设为
     * YUDAO_TIME_ZONE）解释。无法解析时按系统异常（反序列化器抛的不是 InvalidFormatException）。
     */
    private static function toDateTime(string $field, mixed $value): ?\DateTimeImmutable
    {
        $text = match (true) {
            $value instanceof JsonBigInteger => $value->digits,
            is_string($value) => $value,
            is_bool($value) => $value ? 'true' : 'false',
            is_int($value) => (string) $value,
            is_float($value) => self::floatText($value),
            default => throw new \RuntimeException('字段 ' . $field . ' 的日期时间不是标量'),
        };
        if (Validation::isHutoolBlank($text)) {
            return null;
        }
        $text = self::javaTrim($text);
        $zone = new \DateTimeZone(date_default_timezone_get());
        if (preg_match('/^-?\d+\z/', $text) === 1) {
            $millis = SpringNumbers::parseInteger($text, 64) ?? throw new \RuntimeException('字段 ' . $field . ' 的毫秒时间戳超出 Long 范围');
            $seconds = intdiv($millis, 1000);
            $fraction = $millis % 1000;
            if ($fraction < 0) {
                $seconds--;
                $fraction += 1000;
            }
            $time = \DateTimeImmutable::createFromFormat('U.u', sprintf('%d.%06d', $seconds, $fraction * 1000));
            if ($time === false) {
                throw new \RuntimeException('字段 ' . $field . ' 的毫秒时间戳无法表示');
            }

            return $time->setTimezone($zone);
        }
        // Java 的分支条件是 text.contains("T")，只认大写：只有小写 t 的文本走 Hutool DateUtil.parse，抛 DateException
        if (str_contains($text, 'T')) {
            return self::parseIsoDateTime($text, $zone) ?? throw new \RuntimeException('字段 ' . $field . ' 的 ISO 日期时间无法解析');
        }
        foreach (['!Y-m-d H:i:s', '!Y-m-d H:i', '!Y-m-d', '!Y/m/d H:i:s', '!Y/m/d'] as $format) {
            $time = \DateTimeImmutable::createFromFormat($format, $text, $zone);
            $errors = \DateTimeImmutable::getLastErrors();
            if ($time !== false && ($errors === false || ($errors['warning_count'] === 0 && $errors['error_count'] === 0))) {
                return $time->setTimezone($zone);
            }
        }

        throw new \RuntimeException('字段 ' . $field . ' 的日期时间无法解析');
    }

    /**
     * `DateTimeFormatter.ISO_DATE_TIME.parseBest(text, Instant::from, LocalDateTime::from)`（ResolverStyle.STRICT）：
     * `yyyy-MM-ddTHH:mm[:ss[.0~9 位小数]]`，可带偏移 `Z` 或 `±HH:MM[:ss]`（不认 `+08`、`+0800`），偏移后可再带
     * `[区域]`（区域须是已知时区，换算以偏移为准；没有偏移时不能带区域）。大小写：ISO_LOCAL_DATE_TIME 开了
     * parseCaseInsensitive 并延续到偏移，进入本方法后分隔符 `T`、偏移 `Z` 也认小写（调用方只在文本含大写 `T` 时才进来，
     * 例如区域名 `[Asia/Tokyo]` 带大写 T 时，分隔符可以是小写 t）；`[区域]` 前切回 parseCaseSensitive，区域名区分大小写
     * （JDK 25 实测，见 php/AGENTS.md §13）。带偏移时得到瞬间再换到系统时区（LocalDateTimeUtil.of(Instant)），不带偏移时
     * 是墙上时间。年份只支持 4 位；小数超过微秒的部分截掉。
     */
    public static function parseIsoDateTime(string $text, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        $pattern = '/^(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{0,9}))?)?'
            . '(?:([Zz]|[+-]\d{2}:\d{2}(?::\d{2})?)(?:\[([^\]]+)\])?)?\z/';
        if (preg_match($pattern, $text, $m, PREG_UNMATCHED_AS_NULL) !== 1) {
            return null;
        }
        [$year, $month, $day, $hour, $minute] = [(int) $m[1], (int) $m[2], (int) $m[3], (int) $m[4], (int) $m[5]];
        $second = (int) ($m[6] ?? 0);
        if (!checkdate($month, $day, $year) || $hour > 23 || $minute > 59 || $second > 59) {
            return null;
        }
        $micros = (int) substr(str_pad($m[7] ?? '', 9, '0'), 0, 6);
        $wall = sprintf('%04d-%02d-%02d %02d:%02d:%02d.%06d', $year, $month, $day, $hour, $minute, $second, $micros);
        $offset = $m[8] ?? null;
        if ($offset === null) {
            $time = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s.u', $wall, $zone);

            return $time === false ? null : $time;
        }
        $offsetSeconds = 0;
        if ($offset !== 'Z' && $offset !== 'z') {
            $parts = array_map('intval', explode(':', substr($offset, 1)));
            [$offsetHours, $offsetMinutes, $offsetSecs] = [$parts[0], $parts[1], $parts[2] ?? 0];
            if ($offsetMinutes > 59 || $offsetSecs > 59) {
                return null;
            }
            $offsetSeconds = ($offset[0] === '-' ? -1 : 1) * ($offsetHours * 3600 + $offsetMinutes * 60 + $offsetSecs);
            if (abs($offsetSeconds) > 18 * 3600) {
                return null;
            }
        }
        $region = $m[9] ?? null;
        if ($region !== null && !self::isZoneId($region)) {
            return null;
        }
        $utc = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s.u', $wall, new \DateTimeZone('UTC'));
        if ($utc === false) {
            return null;
        }

        return $utc->modify(sprintf('%+d seconds', -$offsetSeconds))->setTimezone($zone);
    }

    /**
     * java.time ZoneId 能解析的写法（子集）：`Z`、`UTC` / `GMT` / `UT`（可带偏移）、`±HH:MM[:ss]`、tzdb 区域名（区分大小写）。
     */
    private static function isZoneId(string $id): bool
    {
        if (preg_match('/^(?:Z|(?:UTC|GMT|UT)(?:[+-]\d{2}:\d{2}(?::\d{2})?)?|[+-]\d{2}:\d{2}(?::\d{2})?)\z/', $id) === 1) {
            return true;
        }

        return in_array($id, \DateTimeZone::listIdentifiers(\DateTimeZone::ALL_WITH_BC), true);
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
