<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\framework\apilog\StringUtils;
use app\framework\web\json\JsonBigInteger;
use app\system\notify\NotifyJson;

/**
 * Hutool 读到的 JSON 值（同 Go `jval`）。对象保持键的出现顺序，重复的键保留第一次的位置、取最后的值。
 *
 * - INT：Integer 或 Long，s 是十进制文本；DECIMAL：BigDecimal，s 是 JSON 里的数字文本；RAW：已按 Hutool 写出规则渲染的
 *   数字文本（来自 Java Double），只用于写出。
 * - 取值转换对照 Hutool 5.8.48 的 JSONObject#getStr、getBool、getInt、getLong、getLocalDateTime、getJSONObject、
 *   getJSONArray（Java 探针实测，见 tests/fixtures/system/sms/hutool_probe.tsv）。
 */
final readonly class JVal
{
    public const int NULL = 0;
    public const int BOOL = 1;
    public const int STRING = 2;
    public const int INT = 3;
    public const int DECIMAL = 4;
    public const int RAW = 5;
    public const int OBJECT = 6;
    public const int ARRAY = 7;

    /**
     * @param list<string> $keys
     * @param list<JVal> $items
     */
    public function __construct(
        public int $kind,
        public bool $b = false,
        public string $s = '',
        public array $keys = [],
        public array $items = [],
    ) {}

    public static function null(): self
    {
        return new self(self::NULL);
    }

    public static function string(string $text): self
    {
        return new self(self::STRING, s: $text);
    }

    /**
     * JSONObject#get(key)：不是对象或没有该键时为 null（Java null）；键存在而值为 JSON null 时是 NULL 值。
     */
    public function get(string $key): ?self
    {
        if ($this->kind !== self::OBJECT) {
            return null;
        }
        $index = array_search($key, $this->keys, true);

        return $index === false ? null : $this->items[$index];
    }

    public function containsKey(string $key): bool
    {
        return $this->get($key) !== null;
    }

    /**
     * JSONObject#getStr / Convert.toStr：null 为 null，对象与数组是 Hutool 的 JSON 文本（保留 null 成员）。
     */
    public function str(): ?string
    {
        return match ($this->kind) {
            self::NULL => null,
            self::BOOL => $this->b ? 'true' : 'false',
            self::STRING, self::INT, self::RAW => $this->s,
            self::DECIMAL => BigDec::parse($this->s)?->javaString() ?? $this->s,
            default => $this->hutoolJson(false),
        };
    }

    public function strOf(string $key): ?string
    {
        return $this->get($key)?->str();
    }

    /**
     * Convert.toBool(value, null)：null 为 null；数字不为 0 即真；其余按文本（去空白、转小写）是否在 BooleanUtil.TRUE_SET
     * 内，不在时为假（不是 null）。
     */
    public function boolean(): ?bool
    {
        return match ($this->kind) {
            self::NULL => null,
            self::BOOL => $this->b,
            self::INT => $this->s !== '0',
            self::DECIMAL => (float) $this->s != 0.0,
            default => in_array(mb_strtolower(HutoolJson::trim((string) $this->str())), HutoolJson::TRUE_SET, true),
        };
    }

    public function booleanOf(string $key): ?bool
    {
        return $this->get($key)?->boolean();
    }

    /**
     * JSONObject#getLong：无法转换为 null；数字取 longValue，布尔为 1 或 0，文本见 stringToLong。
     */
    public function long(): ?int
    {
        return match ($this->kind) {
            self::BOOL => $this->b ? 1 : 0,
            self::INT => (int) $this->s,
            self::DECIMAL => BigDec::parse($this->s)?->longValue(),
            self::STRING => self::stringToLong($this->s),
            default => null,
        };
    }

    public function longOf(string $key): ?int
    {
        return $this->get($key)?->long();
    }

    /**
     * JSONObject#getInt：同 long，再取低 32 位。
     */
    public function integer(): ?int
    {
        $long = $this->long();
        if ($long === null) {
            return null;
        }
        $low = $long & 0xFFFFFFFF;

        return $low >= 0x80000000 ? $low - 0x100000000 : $low;
    }

    public function integerOf(string $key): ?int
    {
        return $this->get($key)?->integer();
    }

    /**
     * JSONObject#getLocalDateTime(key, null)：数字按毫秒时间戳，文本按 HutoolDate::parse；无法转换为 null。
     */
    public function localDateTime(\DateTimeZone $zone, \DateTimeImmutable $now): ?\DateTimeImmutable
    {
        return match ($this->kind) {
            self::INT, self::DECIMAL => ($millis = $this->long()) === null ? null : HutoolDate::fromEpochMillis($millis, $zone),
            self::STRING, self::BOOL => HutoolDate::parse((string) $this->str(), $zone, $now),
            default => null,
        };
    }

    /**
     * JSONObject#getJSONObject(key) 与 JSONArray#getJSONObject(i) 对值的转换：null 为 null，对象原样，文本按 JSON 对象
     * 解析，数字与布尔是空对象，数组抛 ClassCastException。
     */
    public function object(): ?self
    {
        return match ($this->kind) {
            self::NULL => null,
            self::OBJECT => $this,
            self::STRING => HutoolJson::parse($this->s, false),
            self::ARRAY => throw JavaError::castToObject('cn.hutool.json.JSONArray'),
            default => new self(self::OBJECT),
        };
    }

    /**
     * JSONObject#getJSONArray(key) 对值的转换：null 为 null，数组原样，文本按 JSON 数组解析，对象抛 ClassCastException，
     * 数字与布尔抛 JSONException。
     */
    public function array(): ?self
    {
        return match ($this->kind) {
            self::NULL => null,
            self::ARRAY => $this,
            self::STRING => HutoolJson::parse($this->s, true),
            self::OBJECT => throw new JavaError('ClassCastException', 'class cn.hutool.json.JSONObject cannot be cast to class cn.hutool.json.JSONArray'),
            default => throw JavaError::json('JSONArray initial value should be a string or collection or array.'),
        };
    }

    /**
     * JSONArray#getJSONObject(i)：越界与 null 元素都是 null。
     */
    public function objectAt(int $index): ?self
    {
        if ($this->kind !== self::ARRAY || $index < 0 || $index >= count($this->items)) {
            return null;
        }

        return $this->items[$index]->object();
    }

    public function objectOf(string $key): ?self
    {
        return $this->get($key)?->object();
    }

    public function arrayOf(string $key): ?self
    {
        return $this->get($key)?->array();
    }

    /**
     * JSONObject / JSONArray#toString。ignoreNull 为 true 时跳过 null 成员与 null 元素（toJsonStr 的默认配置），false 时
     * 写出 null（从文本解析出来的对象）。
     */
    public function hutoolJson(bool $ignoreNull): string
    {
        switch ($this->kind) {
            case self::NULL:
                return 'null';
            case self::BOOL:
                return $this->b ? 'true' : 'false';
            case self::STRING:
                return HutoolJson::quote($this->s);
            case self::INT:
            case self::RAW:
                return $this->s;
            case self::DECIMAL:
                return BigDec::parse($this->s)?->strippedPlain() ?? $this->s;
            case self::OBJECT:
                $members = [];
                foreach ($this->keys as $i => $key) {
                    if ($ignoreNull && $this->items[$i]->kind === self::NULL) {
                        continue;
                    }
                    $members[] = HutoolJson::quote($key) . ':' . $this->items[$i]->hutoolJson($ignoreNull);
                }

                return '{' . implode(',', $members) . '}';
            default:
                $elements = [];
                foreach ($this->items as $item) {
                    if (!$ignoreNull || $item->kind !== self::NULL) {
                        $elements[] = $item->hutoolJson($ignoreNull);
                    }
                }

                return '[' . implode(',', $elements) . ']';
        }
    }

    /**
     * 把 Jackson 读到的 Object（NotifyJson 的值表示）换成 Hutool 写出时的值：Double 按 NumberUtil.toStr 去掉末尾的 0，
     * 非有限值在 Hutool 里抛 JSONException。
     */
    public static function fromJava(mixed $value): self
    {
        if ($value === null) {
            return self::null();
        }
        if (is_bool($value)) {
            return new self(self::BOOL, b: $value);
        }
        if (is_string($value)) {
            return self::string($value);
        }
        if (is_int($value) || $value instanceof JsonBigInteger) {
            return new self(self::INT, s: NotifyJson::javaString($value));
        }
        if (is_float($value)) {
            if (!is_finite($value)) {
                throw JavaError::json('JSON does not allow non-finite numbers.');
            }
            $text = StringUtils::doubleString($value);
            if (str_contains($text, '.') && strpbrk($text, 'eE') === false) {
                $text = rtrim(rtrim($text, '0'), '.');
            }

            return new self(self::RAW, s: $text);
        }
        if ($value instanceof \stdClass) {
            $keys = [];
            $items = [];
            foreach (get_object_vars($value) as $key => $item) {
                $keys[] = (string) $key;
                $items[] = self::fromJava($item);
            }

            return new self(self::OBJECT, keys: $keys, items: $items);
        }
        if (is_array($value)) {
            return new self(self::ARRAY, items: array_values(array_map(self::fromJava(...), $value)));
        }

        throw JavaError::json('不支持的值类型');
    }

    /**
     * NumberUtil.parseLong 的常见路径：去空白后取开头的数字（可带正负号，小数部分向零取整），后面的内容忽略；以 0x 开头
     * 按十六进制；超出范围按补码回绕；没有数字为 null。Hutool 另外接受千分位逗号、指数等写法，这里不支持（同 Go）。
     */
    private static function stringToLong(string $text): ?int
    {
        $text = HutoolJson::trim($text);
        if ($text === '' || strlen($text) > BigDec::MAX_TEXT) {
            return null;
        }
        $negative = $text[0] === '-';
        $body = ($text[0] === '-' || $text[0] === '+') ? substr($text, 1) : $text;
        if (strlen($body) > 2 && $body[0] === '0' && ($body[1] === 'x' || $body[1] === 'X')) {
            $hex = substr($body, 2);
            if (!ctype_xdigit($hex)) {
                return null;
            }

            return BigDec::wrapInt64($negative, strtolower($hex), 16);
        }
        $digits = substr($body, 0, strspn($body, '0123456789'));
        if ($digits === '') {
            return null;
        }

        return BigDec::wrapInt64($negative, $digits, 10);
    }
}
