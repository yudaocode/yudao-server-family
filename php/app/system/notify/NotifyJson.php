<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\apilog\StringUtils;
use app\framework\db\Db;
use app\framework\web\json\Json;
use app\framework\web\json\JsonBigInteger;

/**
 * 站内信的 JSON 读写，按 Java 实跑对照（Jackson 2.21.4、hutool 5.8.48，探针同 Go `notify` 包）：
 *
 * - 值的表示与 JsonBody::decode 相同：对象是 \stdClass（重复的键位置不变、取最后的值，同 LinkedHashMap#put），数组是
 *   list，整数在 64 位内是 int、超出是 JsonBigInteger，小数是 float（Jackson UntypedObjectDeserializer：Double）。
 * - 写出按 yudao ObjectMapper：Long 超出 ±(2^53-1) 写成字符串，BigInteger 原样写数字，Double 按 Double#toString，
 *   非有限值写成带引号的 Infinity、NaN；字符串按 Jackson 的转义。
 * - 读取库里的列只读第一个根值，其后的文本忽略（JsonUtils 的 ObjectMapper 没有开 FAIL_ON_TRAILING_TOKENS）；
 *   语法按 Jackson 默认（不允许注释、前导零、NaN、未转义的控制字符），出错按系统异常。
 */
final class NotifyJson
{
    private const int MAX_DEPTH = 1000;

    private string $text;
    private int $pos = 0;
    private bool $rawNumbers;

    private function __construct(string $text, bool $rawNumbers)
    {
        $this->text = $text;
        $this->rawNumbers = $rawNumbers;
    }

    /**
     * 读取模板参数名列（JacksonTypeHandler，`List<String>`）：NULL 与空白文本（MyBatis-Plus StringUtils.isBlank，即
     * Character.isWhitespace）为 null；成员按 Jackson StringDeserializer：字符串原样、数字取原文、布尔为 true/false、
     * null 保留，对象与数组报错。
     *
     * @return list<string|null>|null
     */
    public static function decodeParams(?string $text): ?array
    {
        if ($text === null || !Db::hasText($text)) {
            return null;
        }
        $value = (new self($text, true))->readRoot();
        if ($value === null) {
            return null;
        }
        if (!is_array($value)) {
            throw new \UnexpectedValueException('站内信模板的 params 不是字符串数组');
        }
        $params = [];
        foreach ($value as $item) {
            $params[] = match (true) {
                $item === null => null,
                is_string($item) => $item,
                is_bool($item) => $item ? 'true' : 'false',
                $item instanceof JsonNumberText => $item->text,
                default => throw new \UnexpectedValueException('站内信模板的 params 成员不是字符串'),
            };
        }

        return $params;
    }

    /**
     * 字符串列表写库（JacksonTypeHandler，`List<String>` 写成 JSON 数组，null 成员写 null）。
     *
     * @param list<string|null> $params
     */
    public static function encodeParams(array $params): string
    {
        return '[' . implode(',', array_map(static fn(?string $param): string => $param === null ? 'null' : StringUtils::quote($param), $params)) . ']';
    }

    /**
     * 读取站内信的模板参数列（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null，根值不是对象时报错。
     */
    public static function decodeTemplateParams(?string $text): ?\stdClass
    {
        if ($text === null || !Db::hasText($text)) {
            return null;
        }
        $value = (new self($text, false))->readRoot();
        if ($value !== null && !$value instanceof \stdClass) {
            throw new \UnexpectedValueException('system_notify_message.template_params 不是 JSON 对象');
        }

        return $value;
    }

    /**
     * 按 yudao ObjectMapper 写出 JSON 文本。
     */
    public static function write(mixed $value): string
    {
        return match (true) {
            $value === null => 'null',
            is_bool($value) => $value ? 'true' : 'false',
            is_string($value) => StringUtils::quote($value),
            is_int($value) => ($value > -Json::MAX_SAFE_INTEGER && $value < Json::MAX_SAFE_INTEGER) ? (string) $value : '"' . $value . '"',
            is_float($value) => is_finite($value) ? StringUtils::doubleString($value) : '"' . StringUtils::doubleString($value) . '"',
            $value instanceof JsonBigInteger => $value->digits,
            $value instanceof \stdClass => self::writeObject($value),
            is_array($value) => '[' . implode(',', array_map(self::write(...), $value)) . ']',
            default => throw new \UnexpectedValueException('不支持的 JSON 值'),
        };
    }

    private static function writeObject(\stdClass $object): string
    {
        $members = [];
        foreach (get_object_vars($object) as $key => $item) {
            $members[] = StringUtils::quote((string) $key) . ':' . self::write($item);
        }

        return '{' . implode(',', $members) . '}';
    }

    /**
     * Java 的 toString（hutool StrUtil.utf8Str）：Map 是 `{k=v, k2=v2}`，List 是 `[a, b]`，null 成员是 `null`，
     * Double 按 Double#toString。
     */
    public static function javaString(mixed $value): string
    {
        return match (true) {
            $value === null => 'null',
            is_bool($value) => $value ? 'true' : 'false',
            is_string($value) => $value,
            is_int($value) => (string) $value,
            is_float($value) => StringUtils::doubleString($value),
            $value instanceof JsonBigInteger => $value->digits,
            $value instanceof \stdClass => self::mapString($value),
            is_array($value) => '[' . implode(', ', array_map(self::javaString(...), $value)) . ']',
            default => throw new \UnexpectedValueException('不支持的 JSON 值'),
        };
    }

    private static function mapString(\stdClass $object): string
    {
        $members = [];
        foreach (get_object_vars($object) as $key => $item) {
            $members[] = $key . '=' . self::javaString($item);
        }

        return '{' . implode(', ', $members) . '}';
    }

    /**
     * NotifyTemplateServiceImpl.PATTERN_PARAMS `\{(.*?)}` 预编译时不带 DOTALL：`.` 不匹配 Java 的行终止符 \n、\r、
     * U+0085、U+2028、U+2029（\t、\v 等其它控制字符照常匹配）。按出现顺序取出全部参数名（可重复）。
     *
     * @return list<string>
     */
    public static function parseTemplateContentParams(string $content): array
    {
        preg_match_all('/\{([^\n\r\x{85}\x{2028}\x{2029}]*?)\}/u', $content, $matches);

        return array_values($matches[1]);
    }

    /**
     * NotifyTemplateServiceImpl#formatNotifyTemplateContent（hutool StrUtil.format(template, map)）：参数为 null 或空
     * 时原样返回；否则按 Map 的顺序逐个把 `{键}` 全部替换成值的 toString，值为 null 的键跳过。替换依次进行，前面替换
     * 进去的文本里的 `{键}` 也会被后面的键替换。
     */
    public static function formatContent(string $content, ?\stdClass $params): string
    {
        if ($params === null) {
            return $content;
        }
        foreach (get_object_vars($params) as $key => $value) {
            if ($value === null) {
                continue;
            }
            $content = str_replace('{' . $key . '}', self::javaString($value), $content);
        }

        return $content;
    }

    private function readRoot(): mixed
    {
        $this->skipWhitespace();

        return $this->readValue(0);
    }

    private function readValue(int $depth): mixed
    {
        if ($depth > self::MAX_DEPTH) {
            throw new \UnexpectedValueException('JSON 嵌套过深');
        }
        $char = $this->text[$this->pos] ?? '';

        return match (true) {
            $char === '{' => $this->readObject($depth + 1),
            $char === '[' => $this->readArray($depth + 1),
            $char === '"' => $this->readString(),
            $char === '-' || ($char !== '' && ctype_digit($char)) => $this->readNumber(),
            default => $this->readLiteral(),
        };
    }

    private function readObject(int $depth): \stdClass
    {
        $object = new \stdClass();
        $this->pos++;
        $this->skipWhitespace();
        if ($this->peek() === '}') {
            $this->pos++;

            return $object;
        }
        while (true) {
            if ($this->peek() !== '"') {
                throw new \UnexpectedValueException('JSON 对象的键不是字符串');
            }
            $key = $this->readString();
            $this->skipWhitespace();
            $this->expect(':');
            $this->skipWhitespace();
            $object->{$key} = $this->readValue($depth);
            $this->skipWhitespace();
            $char = $this->peek();
            $this->pos++;
            if ($char === '}') {
                return $object;
            }
            if ($char !== ',') {
                throw new \UnexpectedValueException('JSON 对象缺少逗号');
            }
            $this->skipWhitespace();
        }
    }

    /**
     * @return list<mixed>
     */
    private function readArray(int $depth): array
    {
        $items = [];
        $this->pos++;
        $this->skipWhitespace();
        if ($this->peek() === ']') {
            $this->pos++;

            return $items;
        }
        while (true) {
            $items[] = $this->readValue($depth);
            $this->skipWhitespace();
            $char = $this->peek();
            $this->pos++;
            if ($char === ']') {
                return $items;
            }
            if ($char !== ',') {
                throw new \UnexpectedValueException('JSON 数组缺少逗号');
            }
            $this->skipWhitespace();
        }
    }

    private function readString(): string
    {
        if (preg_match('/"((?:[^"\\\\\x00-\x1F]|\\\\(?:["\\\\\/bfnrt]|u[0-9A-Fa-f]{4}))*+)"/A', $this->text, $match, 0, $this->pos) !== 1) {
            throw new \UnexpectedValueException('JSON 字符串不合法');
        }
        $this->pos += strlen($match[0]);
        // 转义交给 json_decode（成对的代理项合成一个字符，单独的代理项报错）
        $value = json_decode($match[0], false, 1, JSON_THROW_ON_ERROR);
        assert(is_string($value));

        return $value;
    }

    private function readNumber(): mixed
    {
        if (preg_match('/-?(?:0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?/A', $this->text, $match, 0, $this->pos) !== 1) {
            throw new \UnexpectedValueException('JSON 数字不合法');
        }
        $text = $match[0];
        $this->pos += strlen($text);
        $next = $this->peek();
        if ($next !== '' && (ctype_digit($next) || $next === '.' || $next === 'e' || $next === 'E')) {
            throw new \UnexpectedValueException('JSON 数字不合法');
        }
        if ($this->rawNumbers) {
            return new JsonNumberText($text);
        }
        if (($match[1] ?? '') === '' && ($match[2] ?? '') === '') {
            $int = filter_var($text, FILTER_VALIDATE_INT);

            return $int === false ? new JsonBigInteger($text) : ($text === '-0' ? 0 : $int);
        }

        return (float) $text;
    }

    private function readLiteral(): mixed
    {
        foreach (['true' => true, 'false' => false, 'null' => null] as $literal => $value) {
            if (substr_compare($this->text, $literal, $this->pos, strlen($literal)) === 0) {
                $this->pos += strlen($literal);

                return $value;
            }
        }

        throw new \UnexpectedValueException('JSON 值不合法');
    }

    private function skipWhitespace(): void
    {
        $this->pos += strspn($this->text, " \t\n\r", $this->pos);
    }

    private function peek(): string
    {
        return $this->text[$this->pos] ?? '';
    }

    private function expect(string $char): void
    {
        if ($this->peek() !== $char) {
            throw new \UnexpectedValueException('JSON 缺少 ' . $char);
        }
        $this->pos++;
    }
}
