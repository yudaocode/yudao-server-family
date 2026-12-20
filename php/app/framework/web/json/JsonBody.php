<?php

declare(strict_types=1);

namespace app\framework\web\json;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\LongList;
use app\framework\web\binding\SpringNumbers;
use app\framework\web\LocalDate;
use app\framework\web\Validation;

/**
 * `@RequestBody` JSON 的读取与按字段类型的标量转换（Jackson 2.21.4 默认行为，php/AGENTS.md 第 4 节）。
 *
 * 已实现的规则（与 Go `web.DecodeJSON` 已实跑的子集一致）：
 * - 开头的 UTF-8 BOM 跳过；空请求体与 `null`：「请求参数类型错误: request body 缺失」；只有 JSON 空白：
 *   「请求参数类型错误」；根值是空串或只含 U+0020 及以下字符的字符串：「请求参数类型错误:」；其它不是对象的根值：
 *   「请求参数类型错误」；语法错误按系统异常。根值之后的内容不影响这些结果（firstRootValue）。
 * - string：数字、布尔转成文本（数字保留原文的写法由 json_decode 决定，见「与 Java 的差异」）；对象、数组报
 *   「请求参数类型错误:字段」。
 * - 超出 64 位的 JSON 整数字面量记为 JsonBigInteger（json_decode 会把它变成浮点）：int / long 字段按系统异常（Jackson
 *   数值越界），string 字段取原文的数字。
 * - int / long：字符串按 Java String#trim 后，空串与 `null` 为 null，否则按十进制解析（可带一个正负号，只认 ASCII
 *   数字），不合法报「请求参数类型错误:去空白后的原值」；JSON 整数越界、小数越界按系统异常，小数在范围内向零截断；
 *   布尔、对象、数组报「请求参数类型错误:字段」。
 * - bool：整数非 0 为 true，小数报「请求参数类型错误:字段」；字符串 trim 后只认 true/True/TRUE、false/False/FALSE。
 * - 根对象的成员按出现先后逐个绑定，同名成员逐次绑定（前面的转换失败先报，最后一次的值生效）；数字成员转成 string 字段时
 *   取原文；数字长度超过 1000（Jackson StreamReadConstraints）在读到该成员时按系统异常。未知成员忽略；根值之后的内容不解析
 *   （firstRootValue）。嵌套对象与数组里的同名成员仍是最后一个生效、数字按 PHP 的写法转文本。
 */
final class JsonBody
{
    /** 请求体上限：32 MiB（Rust、Go 的全局上限）。 */
    public const int MAX_BYTES = 32 * 1024 * 1024;

    private const int INT_MIN = -2147483648;
    private const int INT_MAX = 2147483647;

    /** Jackson 2.21 StreamReadConstraints 默认的数字最大长度。 */
    private const int MAX_NUMBER_LENGTH = 1000;

    /**
     * decode 得到的根对象 → 按出现先后的成员（名字、值、数字成员的原文、是否含超长数字），eachMember 用。
     *
     * @var \WeakMap<\stdClass, list<array{0: string, 1: mixed, 2: ?string, 3: bool}>>|null
     */
    private static ?\WeakMap $rootMembers = null;

    /**
     * 校验 Content-Type 并解析请求体为对象（stdClass）。$recover 为 true（HTTP 请求体的 DTO 绑定）时，根对象残缺返回
     * IncompleteJsonObject，成员只能经 eachMember / bind 读取；为 false 时残缺直接抛语法错误。
     */
    public static function decode(string $contentType, string $body, bool $recover = true): \stdClass
    {
        if ($contentType === '' && $body === '') {
            // AbstractMessageConverterMethodArgumentResolver#readWithMessageConverters：没有 Content-Type 且没有请求体时
            // （noContentType && !message.hasBody()）不报 415，按请求体缺失
            throw ServiceException::typeMismatch(' request body 缺失');
        }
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
        if ($body[strspn($body, " \t\r\n")] === '[') {
            // 根是数组：Jackson 的 BeanDeserializer 在起始记号上就报 MismatchedInputException（没有开启
            // UNWRAP_SINGLE_VALUE_ARRAYS、ACCEPT_EMPTY_ARRAY_AS_NULL_OBJECT），不读其后的内容，残缺的数组同样如此
            throw ServiceException::typeMismatch();
        }
        $body = self::firstRootValue($body);
        try {
            $value = json_decode($body, false, 1001, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            $error = new \RuntimeException('请求体不是合法的 JSON', 0, $e);

            return ($recover ? IncompleteJsonObject::recover($body, $error) : null) ?? throw $error;
        }
        if ($value === null) {
            throw ServiceException::typeMismatch(' request body 缺失');
        }
        if (is_string($value) && preg_match('/^[\x00-\x20]*$/D', $value) === 1) {
            // Jackson 把空串与只含 U+0020 及以下字符的字符串按空串强转处理，强转失败是 InvalidFormatException（值为空串）
            throw ServiceException::raw(400, '请求参数类型错误:');
        }
        if (!$value instanceof \stdClass) {
            throw ServiceException::typeMismatch();
        }
        if (preg_match('/\d{19}/', $body) === 1) {
            $exact = json_decode($body, false, 1001, JSON_THROW_ON_ERROR | JSON_BIGINT_AS_STRING);
            $value = self::markBigIntegers($value, $exact);
            assert($value instanceof \stdClass);
        }
        self::$rootMembers ??= new \WeakMap();
        self::$rootMembers[$value] = self::scanRootMembers($body);

        return $value;
    }

    /**
     * 根对象（已确认是合法 JSON）的成员，按出现先后，同名成员各自保留。成员值逐个解码，嵌套深度与整体解析一致。
     *
     * @return list<array{0: string, 1: mixed, 2: ?string, 3: bool}>
     */
    private static function scanRootMembers(string $body): array
    {
        $members = [];
        $length = strlen($body);
        $i = (int) strpos($body, '{') + 1;
        while ($i < $length) {
            $i += strspn($body, " \t\r\n", $i);
            if ($body[$i] === '}') {
                break;
            }
            $keyEnd = self::stringEnd($body, $i) ?? $length;
            $name = json_decode(substr($body, $i, $keyEnd - $i), false, 512, JSON_THROW_ON_ERROR);
            $i = $keyEnd + strspn($body, " \t\r\n", $keyEnd) + 1;
            $i += strspn($body, " \t\r\n", $i);
            $start = $i;
            $i = self::valueEnd($body, $i);
            $span = substr($body, $start, $i - $start);
            $value = json_decode($span, false, 1000, JSON_THROW_ON_ERROR);
            if (preg_match('/\d{19}/', $span) === 1) {
                $value = self::markBigIntegers($value, json_decode($span, false, 1000, JSON_THROW_ON_ERROR | JSON_BIGINT_AS_STRING));
            }
            $number = $span[0] === '-' || ctype_digit($span[0]);
            $members[] = [(string) $name, $value, $number ? $span : null, self::hasOverlongNumber($span)];
            $i += strspn($body, " \t\r\n", $i);
            if (($body[$i] ?? '}') !== ',') {
                break;
            }
            $i++;
        }

        return $members;
    }

    /**
     * 成员值（字符串、容器、数字或字面量）结束的位置。
     */
    private static function valueEnd(string $body, int $start): int
    {
        $length = strlen($body);
        $first = $body[$start];
        if ($first === '"') {
            return self::stringEnd($body, $start) ?? $length;
        }
        if ($first !== '{' && $first !== '[') {
            return $start + strcspn($body, ",} \t\r\n", $start);
        }
        $depth = 0;
        for ($i = $start; $i < $length;) {
            $i += strcspn($body, '"{}[]', $i);
            if ($i >= $length) {
                break;
            }
            if ($body[$i] === '"') {
                $i = self::stringEnd($body, $i) ?? $length;
                continue;
            }
            $depth += $body[$i] === '{' || $body[$i] === '[' ? 1 : -1;
            $i++;
            if ($depth === 0) {
                return $i;
            }
        }

        return $length;
    }

    /**
     * 成员值里（字符串之外）有没有超过 Jackson 长度上限的数字：整数按数字个数，小数与指数写法按整个记号的长度。
     */
    private static function hasOverlongNumber(string $span): bool
    {
        if (preg_match('/\d{' . self::MAX_NUMBER_LENGTH . '}/', $span) !== 1) {
            return false;
        }
        $bare = (string) preg_replace('/"(?:[^"\\\\]++|\\\\.)*+"/s', '""', $span);
        preg_match_all('/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/', $bare, $matches);
        foreach ($matches[0] as $number) {
            $plain = strpbrk($number, '.eE') === false;
            if (($plain ? strlen(ltrim($number, '-')) : strlen($number)) > self::MAX_NUMBER_LENGTH) {
                return true;
            }
        }

        return false;
    }

    /**
     * Jackson 只读根值（Spring 的 ObjectMapper 没有开 FAIL_ON_TRAILING_TOKENS），其后的内容不解析，截到第一个根值交给
     * json_decode；Jackson 读第一个记号就报语法错误的写法原样返回，由 json_decode 失败（系统异常）。对照 Jackson 2.21.4
     * 实跑（`tests/fixtures/framework/web/jackson_root/`）：
     * - 对象、数组：按括号与字符串配对截到第一个完整的根值（同 Go `json.Decoder#Decode`），没有配对完整时原样返回。
     * - 字符串：截到结束的引号，内容是否合法由 json_decode 判定。
     * - `true`、`false`、`null`：其后是结尾、小于 `0` 的字节、`]`、`}`，或不是 Java 标识符字符的 ASCII 时截断
     *   （UTF8StreamJsonParser#_matchToken2、#_checkMatchEnd）；字母、数字、`_`、DEL 与任何非 ASCII 字节报错（非 ASCII
     *   时 `_decodeCharForError` 把首字节再读一次当后续字节，按非法 UTF-8 报错）。
     * - 数字：照 JSON 语法（不允许前导零、`1.`、`1e`），其后只能是结尾或空格、制表、回车、换行（根层的
     *   `_verifyRootSpace`），否则报错。
     */
    public static function firstRootValue(string $body): string
    {
        $length = strlen($body);
        $start = strspn($body, " \t\r\n");
        if ($start >= $length) {
            return $body;
        }
        $first = $body[$start];
        if ($first !== '{' && $first !== '[') {
            $end = match (true) {
                $first === '"' => self::stringEnd($body, $start),
                $first === 't', $first === 'f', $first === 'n' => self::literalEnd($body, $start),
                $first === '-', ctype_digit($first) => self::numberEnd($body, $start),
                default => null,
            };

            return $end === null ? $body : substr($body, 0, $end);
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
     * 根字符串结束引号之后的位置；没有结束引号时为 null。
     */
    public static function stringEnd(string $body, int $start): ?int
    {
        $length = strlen($body);
        for ($i = $start + 1; $i < $length; $i += 2) {
            $i += strcspn($body, '"\\', $i);
            if ($i >= $length) {
                return null;
            }
            if ($body[$i] === '"') {
                return $i + 1;
            }
        }

        return null;
    }

    /**
     * 根字面量 `true`、`false`、`null` 之后的位置；Jackson 会报错的写法为 null。
     */
    private static function literalEnd(string $body, int $start): ?int
    {
        foreach (['true', 'false', 'null'] as $literal) {
            if (substr_compare($body, $literal, $start, strlen($literal)) !== 0) {
                continue;
            }
            $end = $start + strlen($literal);
            if ($end >= strlen($body)) {
                return $end;
            }
            $next = ord($body[$end]);
            if ($next < 0x30 || $next === 0x5D || $next === 0x7D) {
                return $end;
            }
            // ASCII 里的 Java 标识符字符（字母、数字、_、可忽略的 DEL）与非 ASCII 字节报错
            if ($next >= 0x7F || ctype_alnum($body[$end]) || $body[$end] === '_') {
                return null;
            }

            return $end;
        }

        return null;
    }

    /**
     * 根数字之后的位置；不合 JSON 数字语法，或其后不是结尾与四种空白时为 null。
     */
    private static function numberEnd(string $body, int $start): ?int
    {
        if (preg_match('/-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/A', $body, $match, 0, $start) !== 1) {
            return null;
        }
        $end = $start + strlen($match[0]);
        if ($end < strlen($body) && strspn($body, " \t\r\n", $end, 1) !== 1) {
            return null;
        }

        return $end;
    }

    /**
     * 对照两次解析：普通解析得到浮点、按 JSON_BIGINT_AS_STRING 解析得到数字串的位置，是超出 64 位的整数字面量。
     */
    public static function markBigIntegers(mixed $plain, mixed $exact): mixed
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
     * datetime（LocalDateTime）、date（LocalDate）、raw（原样保留）、map。
     *
     * 成员的先后与残缺请求体的处理见 eachMember；未知成员忽略。
     *
     * @param array<string, string> $types 字段名 → 类型（结果按这个顺序）
     * @return array<string, mixed>
     */
    public static function bind(\stdClass $object, array $types): array
    {
        $result = array_fill_keys(array_keys($types), null);
        self::eachMember($object, static function (string $name, mixed $value, ?string $number = null) use ($types, &$result): void {
            if (isset($types[$name])) {
                $result[$name] = $number !== null && $types[$name] === 'string' ? $number : self::convert($name, $types[$name], $value);
            }
        });

        return $result;
    }

    /**
     * DTO 绑定读取请求体成员的唯一入口（bind 与自行转换嵌套结构的 CodegenUpdateReqVO 共用）：按成员在请求体里的先后交给
     * $visit（Jackson BeanDeserializer 边读边绑定，报文档里第一个转换错误；独立验收 f12cbfe 的
     * `{"password":{…},"username":[…]}` Java 报 password）。请求体残缺（IncompleteJsonObject）时依次交出出错前完整的
     * 成员与正在读的容器成员（空容器，只表示种类），都没有出错时抛原来的语法错误。
     *
     * decode 得到的根对象按出现先后交出全部成员，同名成员逐个交出（Jackson 逐次绑定，前面的值转换失败时先报；Jackson 2.21.4
     * 实跑，共用 E2E `test_client_json_duplicate_keys_and_order`）；数字成员另交出原文（第三个参数），含超长数字的成员在交出
     * 时按系统异常。其它对象（嵌套对象、残缺请求体）同名成员只交出最后一个值、位置在第一次出现处（json_decode 与残缺扫描
     * 相同）——已知差异，只出现在重名的请求体上。残缺请求体里正在读的容器只看起始记号，
     * 容器里已读出的元素不逐个转换（如 `{"menuIds":["abc",` PHP 报语法错误，Jackson 应先报该元素的转换错误，未实跑），
     * 只出现在本身有语法错误的请求体上，两边都是失败，差在先报哪一个错误。
     *
     * @param \Closure(string, mixed, ?string=): void $visit
     */
    public static function eachMember(\stdClass $object, \Closure $visit): void
    {
        if ($object instanceof IncompleteJsonObject) {
            $object->visit($visit);
        }
        $members = self::$rootMembers[$object] ?? null;
        if ($members !== null) {
            foreach ($members as [$name, $value, $number, $overlong]) {
                if ($overlong) {
                    throw new \RuntimeException('请求体成员 ' . $name . ' 的数字超过 Jackson 的长度上限 ' . self::MAX_NUMBER_LENGTH);
                }
                $visit($name, $value, $number);
            }

            return;
        }
        foreach (get_object_vars($object) as $name => $value) {
            $visit((string) $name, $value);
        }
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
            'date' => self::toLocalDate($field, $value),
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
     * 区分，由调用方按 Java 的后续处理（如 CollUtil.join 写成文本 `null`）。不是数组时按类型错误；空串与只含不大于
     * U+0020 字符的字符串走 StdDeserializer#_deserializeFromEmptyString 的强制转换失败（InvalidFormatException，值为空串），
     * 报「请求参数类型错误:」（Java 9be291b8 实跑，共用 E2E `test_client_status_range_and_json_binding`）。
     *
     * @return list<string|null>
     */
    private static function toStringList(string $field, mixed $value): array
    {
        if (is_string($value) && preg_match('/[^\x00-\x20]/', $value) !== 1) {
            throw ServiceException::raw(400, '请求参数类型错误:');
        }
        if (!is_array($value)) {
            throw ServiceException::typeMismatch($field);
        }

        return array_values(array_map(static fn(mixed $item): ?string => $item === null ? null : self::toString($field, $item), $value));
    }

    /**
     * `LocalDate`（yudao ObjectMapper 注册的 jackson-datatype-jsr310 LocalDateDeserializer.INSTANCE，宽松模式）。Java 实跑
     * （output/php-localdate.r1，单测 LocalDateTest）：
     *
     * - 字符串按 String#trim 后为空是 null；第 11 个字符是大写 `T` 时去掉一个结尾的 `Z`、按 ISO_LOCAL_DATE_TIME 取日期，
     *   否则按 ISO_LOCAL_DATE；不合法报「请求参数类型错误:去空白后的文本」（InvalidFormatException）；
     * - 整数按纪元日（LocalDate.ofEpochDay），超出范围按系统异常；小数、布尔、对象报「请求参数类型错误:字段」；
     * - 数组见 arrayToLocalDate。
     */
    private static function toLocalDate(string $field, mixed $value): ?LocalDate
    {
        if (is_string($value)) {
            $text = self::javaTrim($value);
            if ($text === '') {
                return null;
            }
            $date = strlen($text) > 10 && $text[10] === 'T'
                ? LocalDate::parseDateTime(str_ends_with($text, 'Z') ? substr($text, 0, -1) : $text)
                : LocalDate::parse($text);

            return $date ?? throw ServiceException::typeMismatch($text);
        }
        if (is_int($value)) {
            return LocalDate::ofEpochDay($value) ?? throw new \RuntimeException('字段 ' . $field . ' 的纪元日超出 LocalDate 范围');
        }
        if ($value instanceof JsonBigInteger) {
            throw new \RuntimeException('字段 ' . $field . ' 的纪元日超出 Long 范围');
        }
        if (is_array($value)) {
            return self::arrayToLocalDate($field, $value);
        }

        throw ServiceException::typeMismatch($field);
    }

    /**
     * LocalDateDeserializer 的数组分支按记号读：`[]` 是 null；第一个记号不是整数时报「请求参数类型错误:字段」；否则年取它，
     * 月、日各取下一个记号（是整数取值，不是整数记为 -1，嵌套的数组、对象只消耗起始记号）；再下一个记号不是数组结束时报
     * 「请求参数类型错误:字段」；最后 LocalDate.of 不合法（含 -1）按系统异常。整数超出 int 按系统异常（getIntValue）。
     *
     * @param array<mixed> $value
     */
    private static function arrayToLocalDate(string $field, array $value): ?LocalDate
    {
        $tokens = self::tokens($value);
        if ($tokens === []) {
            return null;
        }
        $intValue = static function (mixed $token) use ($field): int {
            if (!is_int($token) || $token < self::INT_MIN || $token > self::INT_MAX) {
                throw new \RuntimeException('字段 ' . $field . ' 的日期数组成员超出 int 范围');
            }

            return $token;
        };
        $isInt = static fn(mixed $token): bool => is_int($token) || $token instanceof JsonBigInteger;
        if (!$isInt($tokens[0])) {
            throw ServiceException::typeMismatch($field);
        }
        $year = $intValue($tokens[0]);
        $month = isset($tokens[1]) && $isInt($tokens[1]) ? $intValue($tokens[1]) : -1;
        $day = isset($tokens[2]) && $isInt($tokens[2]) ? $intValue($tokens[2]) : -1;
        // 数组之后的记号（外层对象的下一个成员名或结束）不是数组结束
        if (($tokens[3] ?? '') !== ']') {
            throw ServiceException::typeMismatch($field);
        }

        return LocalDate::of($year, $month, $day) ?? throw new \RuntimeException('字段 ' . $field . ' 的日期数组不是合法日期');
    }

    /**
     * 数组成员展开成 Jackson 的记号序列（不含最外层的起止括号），之后补上外层的 `]`：整数原样，超出 64 位的整数是
     * JsonBigInteger，嵌套的数组、对象以 `[`、`{` 开始、`]`、`}` 结束（对象的成员名记为 `:`），其它标量记为 `.`。
     *
     * @param array<mixed> $value
     * @return list<mixed>
     */
    private static function tokens(array $value, bool $outer = true): array
    {
        $tokens = [];
        foreach ($value as $item) {
            if (is_array($item)) {
                $tokens = [...$tokens, '[', ...self::tokens($item, false), ']'];
            } elseif ($item instanceof \stdClass) {
                $tokens[] = '{';
                foreach (get_object_vars($item) as $member) {
                    $tokens = [...$tokens, ':', ...self::tokens([$member], false)];
                }
                $tokens[] = '}';
            } else {
                $tokens[] = is_int($item) || $item instanceof JsonBigInteger ? $item : '.';
            }
        }
        if ($outer && $tokens !== []) {
            $tokens[] = ']';
        }

        return $tokens;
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
     * 是墙上时间。年份只支持 4 位。
     *
     * 小数超过微秒时按微秒四舍五入（逢 5 进位，可进到下一秒、下一天）：Java 的 LocalDateTime 留着纳秒，写库与作查询参数时
     * pgjdbc 42.7.14、Connector/J 都四舍五入到微秒（PostgreSQL 租户过期时间实测 `.123456789` 存 `.123457`、`.9999999` 进到
     * 下一秒），PHP 只有微秒，解析时就按同样规则舍入，落库和比较与 Java 相同；Java 不经数据库直接回显请求时间的地方会差这
     * 一点（php/AGENTS.md 第 13 节）。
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
        $micros = intdiv((int) str_pad($m[7] ?? '', 9, '0') + 500, 1000);
        $wall = sprintf('%04d-%02d-%02d %02d:%02d:%02d.%06d', $year, $month, $day, $hour, $minute, $second, $micros % 1_000_000);
        if ($micros === 1_000_000) {
            // 进位按墙上时间加一秒（LocalDateTime 的运算，不经时区）
            $carried = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s.u', $wall, new \DateTimeZone('UTC'));
            if ($carried === false) {
                return null;
            }
            $wall = $carried->modify('+1 second')->format('Y-m-d H:i:s.u');
        }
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
            // NumberInput.parseInt 遇到非 ASCII 数字回落到 Integer.parseInt / Long.parseLong，收 Unicode 十进制数字
            $digits = SpringNumbers::javaDigits($trimmed) ?? throw ServiceException::typeMismatch($trimmed);
            $number = filter_var($digits, FILTER_VALIDATE_INT, ['options' => ['min_range' => $min, 'max_range' => $max]]);
            if ($number === false) {
                // 前导零（filter_var 不接受）或越界
                $plain = ltrim(ltrim($digits, '+-'), '0');
                $normalized = (str_starts_with($digits, '-') ? '-' : '') . ($plain === '' ? '0' : $plain);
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
