<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 org.apache.tika.mime.MediaType：小写的 type/subtype 加按键排序的参数，相等与排序都按规范化后的字符串。
 */
final class MediaType
{
    /** Java 正则 \s 的字符集合（比 PCRE 的 \s 在旧版本里多一个 \x0B）。 */
    private const string WS = ' \t\n\x0B\f\r';

    /**
     * MediaType.VALID_CHARS。Java 源码里的 `\c\(` 是控制字符转义（0x1C），其余字符与 RFC 2045 的 token 排除集一致。
     */
    private const string VALID_CHARS = '([^\x1c()<>@,;:\\\\"/\[\]?=' . self::WS . ']+)';

    private static ?self $octetStream = null;

    private static ?self $empty = null;

    private static ?self $textPlain = null;

    private static ?self $textHtml = null;

    private static ?self $applicationXml = null;

    private static ?self $applicationZip = null;

    /**
     * @param array<string, string> $params
     */
    private function __construct(
        public readonly string $str,
        public readonly int $slash,
        public readonly int $semicolon,
        public readonly array $params,
    ) {}

    public static function octetStream(): self
    {
        return self::$octetStream ??= self::mustSimple('application/octet-stream');
    }

    public static function empty(): self
    {
        return self::$empty ??= self::mustSimple('application/x-empty');
    }

    public static function textPlain(): self
    {
        return self::$textPlain ??= self::mustSimple('text/plain');
    }

    public static function textHtml(): self
    {
        return self::$textHtml ??= self::mustSimple('text/html');
    }

    public static function applicationXml(): self
    {
        return self::$applicationXml ??= self::mustSimple('application/xml');
    }

    public static function applicationZip(): self
    {
        return self::$applicationZip ??= self::mustSimple('application/zip');
    }

    private static function mustSimple(string $s): self
    {
        return self::parse($s) ?? throw new \LogicException('filetype: invalid media type ' . $s);
    }

    /**
     * MediaType(String, String, Map)：类型名、子类型名去空白并转小写，参数按键排序。
     *
     * @param array<string, string> $params
     */
    public static function create(string $type, string $subtype, array $params): self
    {
        $type = JavaStrings::toLower(trim($type, "\x00..\x20"));
        $subtype = JavaStrings::toLower(trim($subtype, "\x00..\x20"));
        $slash = strlen($type);
        $semicolon = $slash + 1 + strlen($subtype);
        if ($params === []) {
            return new self($type . '/' . $subtype, $slash, $semicolon, []);
        }
        $sorted = [];
        foreach ($params as $k => $v) {
            $sorted[JavaStrings::toLower(trim((string) $k, "\x00..\x20"))] = $v;
        }
        $keys = array_map('strval', array_keys($sorted));
        usort($keys, static fn(string $a, string $b): int => strcmp($a, $b));
        $str = $type . '/' . $subtype;
        $normalized = [];
        foreach ($keys as $k) {
            $v = $sorted[$k];
            $normalized[$k] = $v;
            $str .= '; ' . $k . '=';
            if (strpbrk($v, "()<>@,;:\\\"/[]?= \t\n\x0B\f\r") !== false) {
                $str .= '"';
                for ($i = 0, $n = strlen($v); $i < $n; $i++) {
                    if (str_contains('()<>@,;:\\"/[]?=', $v[$i])) {
                        $str .= '\\';
                    }
                    $str .= $v[$i];
                }
                $str .= '"';
            } else {
                $str .= $v;
            }
        }

        return new self($str, $slash, $semicolon, $normalized);
    }

    /**
     * MediaType(MediaType, Map)：在已有类型上并入参数，同名参数以新值为准。
     *
     * @param array<string, string> $params
     */
    public static function withParams(self $t, array $params): self
    {
        return self::create($t->typeName(), $t->subtype(), $params + $t->params);
    }

    private static function isSimpleName(string $name): bool
    {
        return preg_match('/\A[-+._0-9a-z]+\z/', $name) === 1;
    }

    /**
     * MediaType.parse：无法解析时返回 null。
     */
    public static function parse(string $s): ?self
    {
        $slash = strpos($s, '/');
        if ($slash === false) {
            return null;
        }
        if (self::isSimpleName(substr($s, 0, $slash)) && self::isSimpleName(substr($s, $slash + 1))) {
            return new self($s, $slash, strlen($s), []);
        }
        $ws = '[' . self::WS . ']*';
        $main = '~\A' . $ws . self::VALID_CHARS . $ws . '/' . $ws . self::VALID_CHARS . $ws . '(\z|;.*)\z~su';
        if (preg_match($main, $s, $m) === 1) {
            return self::create($m[1], $m[2], self::parseParameters($m[3]));
        }
        // CHARSET_FIRST_PATTERN（TIKA-350：charset 参数写在最前）。Java 源码里的 `[^\c;\s]` 中 `\c;` 是控制字符 `{`，
        // 并不排除分号，这里按实际语义还原。
        $charsetFirst = '~\A' . $ws . '(charset' . $ws . '=' . $ws . '[^{' . self::WS . ']+)' . $ws . ';' . $ws
            . self::VALID_CHARS . $ws . '/' . $ws . self::VALID_CHARS . $ws . '\z~isu';
        if (preg_match($charsetFirst, $s, $m) === 1) {
            return self::create($m[2], $m[3], self::parseParameters($m[1]));
        }

        return null;
    }

    /**
     * MediaType.parseParameters：把 `; k1=v1; k2=v2` 拆成键值对，与 Java 一样不完整处理带引号的分号和等号。
     *
     * @return array<string, string>
     */
    private static function parseParameters(string $s): array
    {
        $params = [];
        while ($s !== '') {
            $key = $s;
            $value = '';
            $semi = strpos($s, ';');
            if ($semi !== false) {
                $key = substr($s, 0, $semi);
                $s = substr($s, $semi + 1);
            } else {
                $s = '';
            }
            $eq = strpos($key, '=');
            if ($eq !== false) {
                $value = substr($key, $eq + 1);
                $key = substr($key, 0, $eq);
            }
            $key = trim($key, "\x00..\x20");
            if ($key !== '') {
                $params[$key] = self::unquote(trim($value, "\x00..\x20"));
            }
        }

        return $params;
    }

    private static function unquote(string $s): string
    {
        return rtrim(ltrim($s, '"\''), '"\'');
    }

    public function toString(): string
    {
        return $this->str;
    }

    public function typeName(): string
    {
        return substr($this->str, 0, $this->slash);
    }

    public function subtype(): string
    {
        return substr($this->str, $this->slash + 1, $this->semicolon - $this->slash - 1);
    }

    public function hasParameters(): bool
    {
        return $this->params !== [];
    }

    /**
     * getBaseType：去掉参数。
     */
    public function baseType(): self
    {
        if ($this->params === []) {
            return $this;
        }

        return self::parse(substr($this->str, 0, $this->semicolon)) ?? $this;
    }

    public function equals(?self $other): bool
    {
        return $other !== null && $this->str === $other->str;
    }
}
