<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\framework\web\JavaCharsets;

/**
 * Hutool JSON 的读取与写出（同 Go `hutoolParseJSON`、`hutoolQuote`）。
 *
 * 只接受标准 JSON：Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，这里一律按解析失败处理（JSONException）。
 * 文本后面多余的内容与 Hutool 一样被忽略。数字按 Hutool JSONTokener 归类：没有小数点与指数的按 Integer、Long，超出 Long
 * 与 `-0` 是字符串，其余是 BigDecimal。
 */
final class HutoolJson
{
    /** BooleanUtil.TRUE_SET。 */
    public const array TRUE_SET = ['true', 'yes', 'y', 't', 'ok', '1', 'on', '是', '对', '真', '對', '√'];

    private const int MAX_DEPTH = 1000;

    /** CharUtil.isBlankChar：Go unicode.IsSpace、Zs 与 Hutool 额外列出的字符。 */
    private const string BLANK = '[\x{9}-\x{D}\x{20}\x{85}\x{A0}\x{2007}\x{202F}\x{FEFF}\x{202A}\x{0}\x{3164}\x{2800}\x{2028}\x{2029}\p{Zs}]';

    private string $text;
    private int $pos = 0;
    private bool $dropNull;

    private function __construct(string $text, bool $dropNull)
    {
        $this->text = $text;
        $this->dropNull = $dropNull;
    }

    /**
     * JSONUtil.parseObj(text)（asArray 为 false）或 JSONUtil.parseArray(text)。解析对象时保留 null 成员；解析数组时丢弃
     * null 成员与 null 元素（Hutool 此时按忽略 null 创建）。
     */
    public static function parse(string $text, bool $asArray): JVal
    {
        $text = self::trim(JavaCharsets::scrubPerByte($text));
        $want = $asArray ? '[' : '{';
        if ($text === '' || $text[0] !== $want) {
            throw JavaError::json($asArray ? "A JSONArray text must start with '['" : "A JSONObject text must begin with '{'");
        }
        try {
            return (new self($text, $asArray))->value(0);
        } catch (\UnexpectedValueException) {
            throw JavaError::json('JSON 格式不正确');
        }
    }

    /**
     * Hutool StrUtil.trim（CharUtil.isBlankChar）。
     */
    public static function trim(string $text): string
    {
        $trimmed = preg_replace('/^' . self::BLANK . '+|' . self::BLANK . '+\z/u', '', $text);

        return $trimmed ?? $text;
    }

    public static function isBlank(string $text): bool
    {
        return self::trim($text) === '';
    }

    /**
     * JSONUtil.quote：只转义 `"`、`\`、\b \t \n \f \r，以及 U+0000–U+001F、U+0080–U+00A0、U+2000–U+2010、
     * U+2028–U+202F、U+2066–U+206F（\u 加小写十六进制）；`/` 与 U+007F 不转义，增补平面的字符原样。
     */
    public static function quote(string $text): string
    {
        $escaped = preg_replace_callback(
            '/["\\\\\x{0}-\x{1F}\x{80}-\x{A0}\x{2000}-\x{2010}\x{2028}-\x{202F}\x{2066}-\x{206F}]/u',
            static function (array $match): string {
                $char = $match[0];

                return match ($char) {
                    '"' => '\\"',
                    '\\' => '\\\\',
                    "\x08" => '\\b',
                    "\t" => '\\t',
                    "\n" => '\\n',
                    "\x0C" => '\\f',
                    "\r" => '\\r',
                    default => sprintf('\\u%04x', mb_ord($char, 'UTF-8')),
                };
            },
            $text,
        );

        return '"' . ($escaped ?? $text) . '"';
    }

    private function value(int $depth): JVal
    {
        $this->skipWhitespace();
        $char = $this->text[$this->pos] ?? '';
        if ($char === '{' || $char === '[') {
            if ($depth + 1 > self::MAX_DEPTH) {
                throw new \UnexpectedValueException('嵌套过深');
            }

            return $char === '{' ? $this->object($depth + 1) : $this->array($depth + 1);
        }
        if ($char === '"') {
            return JVal::string($this->string());
        }
        if ($char === '-' || ($char !== '' && ctype_digit($char))) {
            return $this->number();
        }
        foreach (['true' => true, 'false' => false] as $literal => $value) {
            if (substr_compare($this->text, $literal, $this->pos, strlen($literal)) === 0) {
                $this->pos += strlen($literal);

                return new JVal(JVal::BOOL, b: $value);
            }
        }
        if (substr_compare($this->text, 'null', $this->pos, 4) === 0) {
            $this->pos += 4;

            return JVal::null();
        }

        throw new \UnexpectedValueException('JSON 值不合法');
    }

    private function object(int $depth): JVal
    {
        $keys = [];
        $items = [];
        $index = [];
        $this->pos++;
        $this->skipWhitespace();
        if ($this->peek() === '}') {
            $this->pos++;
        } else {
            while (true) {
                $this->skipWhitespace();
                if ($this->peek() !== '"') {
                    throw new \UnexpectedValueException('JSON 对象的键不是字符串');
                }
                $key = $this->string();
                $this->skipWhitespace();
                $this->expect(':');
                $item = $this->value($depth);
                if (isset($index[$key])) {
                    $items[$index[$key]] = $item;
                } else {
                    $index[$key] = count($keys);
                    $keys[] = $key;
                    $items[] = $item;
                }
                $this->skipWhitespace();
                $char = $this->peek();
                $this->pos++;
                if ($char === '}') {
                    break;
                }
                if ($char !== ',') {
                    throw new \UnexpectedValueException('JSON 对象缺少逗号');
                }
            }
        }
        if ($this->dropNull) {
            $kept = array_keys(array_filter($items, static fn(JVal $item): bool => $item->kind !== JVal::NULL));
            $keys = array_values(array_map(static fn(int $i): string => $keys[$i], $kept));
            $items = array_values(array_map(static fn(int $i): JVal => $items[$i], $kept));
        }

        return new JVal(JVal::OBJECT, keys: $keys, items: array_values($items));
    }

    private function array(int $depth): JVal
    {
        $items = [];
        $this->pos++;
        $this->skipWhitespace();
        if ($this->peek() === ']') {
            $this->pos++;

            return new JVal(JVal::ARRAY);
        }
        while (true) {
            $item = $this->value($depth);
            if (!$this->dropNull || $item->kind !== JVal::NULL) {
                $items[] = $item;
            }
            $this->skipWhitespace();
            $char = $this->peek();
            $this->pos++;
            if ($char === ']') {
                return new JVal(JVal::ARRAY, items: $items);
            }
            if ($char !== ',') {
                throw new \UnexpectedValueException('JSON 数组缺少逗号');
            }
        }
    }

    /**
     * 字符串：转义按 JSON；单独的 UTF-16 代理项换成 U+FFFD（同 Go encoding/json）。
     */
    private function string(): string
    {
        if (preg_match('/"((?:[^"\\\\\x00-\x1F]|\\\\(?:["\\\\\/bfnrt]|u[0-9A-Fa-f]{4}))*+)"/A', $this->text, $match, 0, $this->pos) !== 1) {
            throw new \UnexpectedValueException('JSON 字符串不合法');
        }
        $this->pos += strlen($match[0]);
        $body = $match[1];
        if (!str_contains($body, '\\')) {
            return $body;
        }
        // 从左到右逐个转义：成对的代理项原样，单独的代理项换成 U+FFFD，其它转义（含 `\\`）原样
        $body = preg_replace_callback(
            '/\\\\ud[89ab][0-9a-f]{2}\\\\ud[c-f][0-9a-f]{2}|(\\\\ud[89a-f][0-9a-f]{2})|\\\\(?:u[0-9a-f]{4}|.)/i',
            static fn(array $m): string => ($m[1] ?? '') !== '' ? '\\ufffd' : $m[0],
            $body,
        ) ?? $body;
        $value = json_decode('"' . $body . '"', false, 1, JSON_INVALID_UTF8_SUBSTITUTE);
        if (!is_string($value)) {
            throw new \UnexpectedValueException('JSON 字符串不合法');
        }

        return $value;
    }

    private function number(): JVal
    {
        if (preg_match('/-?(?:0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?/A', $this->text, $match, 0, $this->pos) !== 1) {
            throw new \UnexpectedValueException('JSON 数字不合法');
        }
        $text = $match[0];
        $this->pos += strlen($text);
        if (($match[1] ?? '') === '' && ($match[2] ?? '') === '') {
            if ($text === '-0') {
                return JVal::string($text);
            }
            $int = filter_var($text, FILTER_VALIDATE_INT);

            return $int === false ? JVal::string($text) : new JVal(JVal::INT, s: (string) $int);
        }

        return new JVal(JVal::DECIMAL, s: $text);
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
