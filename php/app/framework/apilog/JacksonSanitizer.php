<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * ApiAccessLogFilter#sanitizeJson：按 Jackson 2.21.4 的默认配置把请求体读成树，递归删除敏感键后紧凑输出（同 Go
 * apilog 的 json.go，用例来自 Jackson 实跑）：
 *
 * - 只读根值，之后的内容不再解析，但根值是数字或 true / false / null 时后面须是空白；
 * - 空白只认空格、\t、\n、\r；不认注释、单引号、未加引号的键、尾逗号、前导零、+1、.5、1.、NaN；
 * - 重复的键保留第一次出现的位置、取最后的值（ObjectNode 用 LinkedHashMap）；
 * - 整数原样输出（-0 输出 0）；浮点按 double 解析后用 Java Double#toString 输出，溢出为 "Infinity" 字符串；
 * - 字符串按 Jackson 转义输出；落单的代理项写成 `?`。
 *
 * 实现按字节边读边写（文本先整理成合法 UTF-8），不建节点树：每个值读完即输出成 JSON 文本，对象成员按键暂存
 * （PHP 数组的插入顺序与覆盖语义同 LinkedHashMap），内存与请求体同一量级。
 */
final class JacksonSanitizer
{
    private const int MAX_DEPTH = 1000;
    private const int MAX_NUMBER_LENGTH = 1000;
    private const int MAX_NAME_LENGTH = 50_000;
    private const int MAX_STRING_LENGTH = 20_000_000;

    private int $length;
    private int $pos = 0;
    private int $depth = 0;

    /**
     * @param list<string> $extraKeys
     */
    private function __construct(
        private readonly string $text,
        private readonly array $extraKeys,
    ) {
        $this->length = strlen($text);
    }

    /**
     * 请求体为空或解析失败时返回 null。
     *
     * @param list<string> $extraKeys 默认敏感键之外再删除的键
     */
    public static function sanitize(string $body, array $extraKeys): ?string
    {
        if ($body === '') {
            return null;
        }
        $parser = new self(StringUtils::scrub($body), $extraKeys);
        try {
            return $parser->parseRoot();
        } catch (\UnexpectedValueException) {
            return null;
        }
    }

    private function parseRoot(): string
    {
        if (!$this->skipSpace()) {
            throw new \UnexpectedValueException('没有内容');
        }
        $first = $this->text[$this->pos];
        $output = $this->parseValue();
        // _verifyRootSpace：根值是数字、true、false、null 时后面必须是空白或结束
        $scalar = $first !== '{' && $first !== '[' && $first !== '"';
        if ($scalar && $this->pos < $this->length && !self::isSpace($this->text[$this->pos])) {
            throw new \UnexpectedValueException('根值后不是空白');
        }

        return $output;
    }

    private static function isSpace(string $char): bool
    {
        return $char === ' ' || $char === "\t" || $char === "\n" || $char === "\r";
    }

    /**
     * 跳过空白，返回是否还有内容。
     *
     * @phpstan-impure
     */
    private function skipSpace(): bool
    {
        $this->pos += strspn($this->text, " \t\n\r", $this->pos);

        return $this->pos < $this->length;
    }

    /**
     * 读一个值并返回脱敏后的 JSON 文本。
     */
    private function parseValue(): string
    {
        if ($this->pos >= $this->length) {
            throw new \UnexpectedValueException('缺少值');
        }
        $char = $this->text[$this->pos];

        return match (true) {
            $char === '{' => $this->parseObject(),
            $char === '[' => $this->parseArray(),
            $char === '"' => StringUtils::quote($this->parseString(self::MAX_STRING_LENGTH)),
            $char === 't' => $this->parseLiteral('true'),
            $char === 'f' => $this->parseLiteral('false'),
            $char === 'n' => $this->parseLiteral('null'),
            $char === '-' || ($char >= '0' && $char <= '9') => $this->parseNumber(),
            default => throw new \UnexpectedValueException('无法识别的值'),
        };
    }

    private function enter(): void
    {
        if (++$this->depth > self::MAX_DEPTH) {
            throw new \UnexpectedValueException('嵌套过深');
        }
    }

    private function parseObject(): string
    {
        $this->enter();
        $this->pos++;
        if (!$this->skipSpace()) {
            throw new \UnexpectedValueException('对象未结束');
        }
        if ($this->text[$this->pos] === '}') {
            $this->pos++;
            $this->depth--;

            return '{}';
        }
        /** @var array<array-key, string> $members 键 → `"键":值`，数字串键会变成整数键，顺序不受影响 */
        $members = [];
        while (true) {
            if (!$this->skipSpace() || $this->text[$this->pos] !== '"') {
                throw new \UnexpectedValueException('缺少键');
            }
            $key = $this->parseString(self::MAX_NAME_LENGTH);
            if (!$this->skipSpace() || $this->text[$this->pos] !== ':') {
                throw new \UnexpectedValueException('缺少冒号');
            }
            $this->pos++;
            if (!$this->skipSpace()) {
                throw new \UnexpectedValueException('缺少值');
            }
            $value = $this->parseValue();
            if (!SanitizeKeys::isSanitizeKey($key, $this->extraKeys)) {
                $members[$key] = StringUtils::quote($key) . ':' . $value;
            }
            if (!$this->skipSpace()) {
                throw new \UnexpectedValueException('对象未结束');
            }
            $char = $this->text[$this->pos++];
            if ($char === '}') {
                $this->depth--;

                return '{' . implode(',', $members) . '}';
            }
            if ($char !== ',') {
                throw new \UnexpectedValueException('对象成员之间缺少逗号');
            }
        }
    }

    private function parseArray(): string
    {
        $this->enter();
        $this->pos++;
        if (!$this->skipSpace()) {
            throw new \UnexpectedValueException('数组未结束');
        }
        if ($this->text[$this->pos] === ']') {
            $this->pos++;
            $this->depth--;

            return '[]';
        }
        $output = '[';
        while (true) {
            if (!$this->skipSpace()) {
                throw new \UnexpectedValueException('数组未结束');
            }
            $output .= $this->parseValue();
            if (!$this->skipSpace()) {
                throw new \UnexpectedValueException('数组未结束');
            }
            $char = $this->text[$this->pos++];
            if ($char === ']') {
                $this->depth--;

                return $output . ']';
            }
            if ($char !== ',') {
                throw new \UnexpectedValueException('数组成员之间缺少逗号');
            }
            $output .= ',';
        }
    }

    /**
     * true / false / null：之后紧跟 Java 标识符字符时报 Unrecognized token。
     */
    private function parseLiteral(string $word): string
    {
        $end = $this->pos + strlen($word);
        if (substr($this->text, $this->pos, strlen($word)) !== $word) {
            throw new \UnexpectedValueException('无法识别的字面量');
        }
        if ($end < $this->length && self::isJavaIdentifierPart($this->charAt($end))) {
            throw new \UnexpectedValueException('无法识别的字面量');
        }
        $this->pos = $end;

        return $word;
    }

    /**
     * 从 pos 开始的一个 UTF-8 字符（文本已是合法 UTF-8，按首字节取长度）。
     */
    private function charAt(int $pos): string
    {
        $lead = ord($this->text[$pos]);
        $size = match (true) {
            $lead < 0x80 => 1,
            $lead >= 0xF0 => 4,
            $lead >= 0xE0 => 3,
            default => 2,
        };

        return substr($this->text, $pos, $size);
    }

    /**
     * Java Character#isJavaIdentifierPart。
     */
    private static function isJavaIdentifierPart(string $char): bool
    {
        if ($char === '$' || $char === '_') {
            return true;
        }
        $code = mb_ord($char, 'UTF-8');
        if ($code !== false && ($code <= 0x08 || ($code >= 0x0E && $code <= 0x1B) || ($code >= 0x7F && $code <= 0x9F))) {
            return true;
        }

        return preg_match('/^[\p{L}\p{Nd}\p{Nl}\p{Mn}\p{Mc}\p{Pc}\p{Sc}\p{Cf}]$/u', $char) === 1;
    }

    /**
     * 读字符串（含两端引号），按 UTF-16 码元计长度、超过 limit 即失败；\u 转义出的代理项成对时合成一个字符，
     * 落单时写成 `?`。
     */
    private function parseString(int $limit): string
    {
        $this->pos++;
        $result = '';
        $units = 0;
        $high = null;
        while (true) {
            // 一段不含引号、反斜杠与控制字符的原文整段照抄
            $run = strcspn($this->text, "\"\\\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0A\x0B\x0C\x0D\x0E\x0F\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1A\x1B\x1C\x1D\x1E\x1F", $this->pos);
            if ($run > 0) {
                if ($high !== null) {
                    $result .= '?';
                    $high = null;
                }
                $chunk = substr($this->text, $this->pos, $run);
                $units += mb_strlen($chunk, 'UTF-8') + (int) preg_match_all('/[\xF0-\xF4]/', $chunk);
                if ($units > $limit) {
                    throw new \UnexpectedValueException('字符串过长');
                }
                $result .= $chunk;
                $this->pos += $run;
            }
            if ($this->pos >= $this->length) {
                throw new \UnexpectedValueException('字符串未结束');
            }
            $char = $this->text[$this->pos++];
            if ($char === '"') {
                if ($high !== null) {
                    $result .= '?';
                }

                return $result;
            }
            if ($char !== '\\') {
                throw new \UnexpectedValueException('未转义的控制字符');
            }
            if ($this->pos >= $this->length) {
                throw new \UnexpectedValueException('转义未结束');
            }
            $escape = $this->text[$this->pos++];
            $unit = match ($escape) {
                '"', '\\', '/', 'b', 'f', 'n', 'r', 't' => ord(match ($escape) {
                    'b' => "\x08",
                    'f' => "\x0C",
                    'n' => "\n",
                    'r' => "\r",
                    't' => "\t",
                    default => $escape,
                }),
                'u' => $this->hexUnit(),
                default => throw new \UnexpectedValueException('无法识别的转义'),
            };
            if (++$units > $limit) {
                throw new \UnexpectedValueException('字符串过长');
            }
            if ($unit >= 0xDC00 && $unit <= 0xDFFF && $high !== null) {
                $result .= mb_chr(0x10000 + (($high - 0xD800) << 10) + ($unit - 0xDC00), 'UTF-8');
                $high = null;
                continue;
            }
            if ($high !== null) {
                $result .= '?';
                $high = null;
            }
            if ($unit >= 0xD800 && $unit <= 0xDBFF) {
                $high = $unit;
            } elseif ($unit >= 0xDC00 && $unit <= 0xDFFF) {
                $result .= '?';
            } else {
                $result .= mb_chr($unit, 'UTF-8');
            }
        }
    }

    private function hexUnit(): int
    {
        $hex = substr($this->text, $this->pos, 4);
        if (strlen($hex) !== 4 || !ctype_xdigit($hex)) {
            throw new \UnexpectedValueException('\\u 转义不完整');
        }
        $this->pos += 4;

        return (int) hexdec($hex);
    }

    private function digits(): int
    {
        $count = strspn($this->text, '0123456789', $this->pos);
        $this->pos += $count;

        return $count;
    }

    private function parseNumber(): string
    {
        $start = $this->pos;
        if ($this->text[$this->pos] === '-') {
            $this->pos++;
        }
        $integerStart = $this->pos;
        $integerLength = $this->digits();
        if ($integerLength === 0 || ($integerLength > 1 && $this->text[$integerStart] === '0')) {
            throw new \UnexpectedValueException('数字格式不正确');
        }
        $floating = false;
        $fractionLength = 0;
        $exponentLength = 0;
        if ($this->pos < $this->length && $this->text[$this->pos] === '.') {
            $floating = true;
            $this->pos++;
            if (($fractionLength = $this->digits()) === 0) {
                throw new \UnexpectedValueException('数字格式不正确');
            }
        }
        if ($this->pos < $this->length && ($this->text[$this->pos] === 'e' || $this->text[$this->pos] === 'E')) {
            $floating = true;
            $this->pos++;
            if ($this->pos < $this->length && ($this->text[$this->pos] === '+' || $this->text[$this->pos] === '-')) {
                $this->pos++;
            }
            if (($exponentLength = $this->digits()) === 0) {
                throw new \UnexpectedValueException('数字格式不正确');
            }
        }
        if ($integerLength + $fractionLength + $exponentLength > self::MAX_NUMBER_LENGTH) {
            throw new \UnexpectedValueException('数字过长');
        }
        $literal = substr($this->text, $start, $this->pos - $start);
        if (!$floating) {
            return $literal === '-0' ? '0' : $literal;
        }
        $value = (float) $literal;
        if (is_infinite($value)) {
            // QUOTE_NON_NUMERIC_NUMBERS：非有限的 double 输出成字符串
            return $value > 0 ? '"Infinity"' : '"-Infinity"';
        }

        return StringUtils::doubleString($value);
    }
}
