<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * 把 tika-mimetypes.xml 里出现的 Java 正则翻译成 PCRE，与 Go 版 javaregex.go 的覆盖范围一致：
 * 字符类、分组、量词、`(?s)` `(?i)`、`\xHH` `\uHHHH`、`\s` `\d` `\w` `\b`。遇到不支持的构造（反向引用、环视、占有量词）
 * 抛出 UnsupportedRegexException，由调用方走手写的等价匹配。
 *
 * 魔数正则按字节模式（不带 `/u`）匹配：Java 把被检测的字节按 ISO-8859-1 解码成字符，所以字节与字符一一对应。
 * 所有字面量都写成 `\xHH`，大于 0xFF 的字符永远匹配不到；非 DOTALL 的 `.` 排除 `\n`、`\r`、`\x85`
 * （Java 的 U+2028、U+2029 在 Latin-1 里不可能出现）；DOTALL 的 `.` 是任意字节。
 * 文件名 glob 的正则按 Unicode 模式（`/u`）匹配，字面量写成 `\x{H}`。
 *
 * 位置断言与 Go 一致：`^` 翻译成 `\A`，`$` 翻译成 `\z`（只匹配字符串末尾），`\b` 只支持出现在整条正则末尾。
 */
final class RegexUtils
{
    /** PCRE 重复次数上限。 */
    private const int REPEAT_LIMIT = 65535;

    /**
     * 编译 Java 正则。$anchoredEnd 为真时对应 String.matches（整串匹配），否则对应 Matcher.lookingAt
     * （从起点开始匹配，不要求匹配到末尾）。
     */
    public static function compile(string $pattern, bool $anchoredEnd, bool $unicode): CompiledRegex
    {
        [$body, $hasAnchor] = self::translate($pattern, $unicode);
        $flags = $unicode ? 'u' : '';
        $anchored = '/\A(?:' . $body . ')' . ($anchoredEnd ? '\z' : '') . '/' . $flags;
        $search = $hasAnchor || $anchoredEnd ? null : '/(?:' . $body . ')/' . $flags;

        return new CompiledRegex($anchored, $search);
    }

    private static function literal(int $c, bool $unicode): string
    {
        if ($unicode) {
            return sprintf('\x{%X}', $c);
        }

        return $c <= 0xFF ? sprintf('\x%02X', $c) : '(?!)';
    }

    private static function classLiteral(int $c, bool $unicode): string
    {
        if (!$unicode && $c > 0xFF) {
            throw new UnsupportedRegexException('filetype: 字节模式的字符类里有超出 Latin-1 的字符');
        }

        return self::literal($c, $unicode);
    }

    private static function isAsciiLetterOrDigit(int $c): bool
    {
        return ($c >= 0x30 && $c <= 0x39) || ($c >= 0x61 && $c <= 0x7A) || ($c >= 0x41 && $c <= 0x5A);
    }

    /**
     * 读取 `\x`、`\u` 的十六进制转义（$i 指向 x 或 u），返回 [值, 新下标]。
     *
     * @param list<int> $rs
     * @return array{0: int, 1: int}
     */
    private static function hexEscape(array $rs, int $i, int $digits, string $pattern): array
    {
        if ($i + $digits >= count($rs)) {
            throw new \RuntimeException('filetype: 十六进制转义不完整: ' . $pattern);
        }
        $h = StringUtils::fromCodePoints(array_slice($rs, $i + 1, $digits));
        if (preg_match('/\A[0-9A-Fa-f]+\z/', $h) !== 1) {
            throw new \RuntimeException('filetype: 十六进制转义非法: ' . $pattern);
        }

        return [(int) hexdec($h), $i + $digits];
    }

    /**
     * 把 Java 正则翻译为 PCRE 正则体（不含定界符），语义保持一致（匹配与否）。
     *
     * @return array{0: string, 1: bool} [正则体, 是否含位置断言]
     */
    private static function translate(string $pattern, bool $unicode): array
    {
        $rs = StringUtils::codePoints($pattern);
        $n = count($rs);
        $out = '';
        $dotAll = false;
        $inClass = false;
        $classNegated = false;
        $cls = '';
        $haveAtom = false;
        $depth = 0;
        $hasAnchor = false;
        // Go 版输出的最后一个字节，只用来判断 \b 前面是不是单词字符（保持与 Go 的取舍一致）
        $last = -1;

        for ($i = 0; $i < $n; $i++) {
            $c = $rs[$i];
            if ($inClass) {
                switch (true) {
                    case $c === 0x5C: // 反斜杠
                        if ($i + 1 >= $n) {
                            throw new \RuntimeException('filetype: 正则以反斜杠结尾: ' . $pattern);
                        }
                        $i++;
                        $e = $rs[$i];
                        if ($e === 0x78) { // x
                            [$v, $i] = self::hexEscape($rs, $i, 2, $pattern);
                            $cls .= self::classLiteral($v, $unicode);
                        } elseif ($e === 0x75) { // u
                            [$v, $i] = self::hexEscape($rs, $i, 4, $pattern);
                            $cls .= self::classLiteral($v, $unicode);
                        } elseif ($e === 0x73) { // s
                            $cls .= '\x20\x09\x0A\x0B\x0C\x0D';
                        } elseif ($e === 0x64) { // d
                            $cls .= '0-9';
                        } elseif ($e === 0x77) { // w
                            $cls .= 'A-Za-z0-9_';
                        } elseif ($e === 0x44 || $e === 0x57) { // D W
                            $cls .= '\\' . chr($e);
                        } elseif ($e === 0x6E) { // n
                            $cls .= '\x0A';
                        } elseif ($e === 0x72) { // r
                            $cls .= '\x0D';
                        } elseif ($e === 0x74) { // t
                            $cls .= '\x09';
                        } elseif ($e === 0x66) { // f
                            $cls .= '\x0C';
                        } elseif ($e < 0x80 && !self::isAsciiLetterOrDigit($e)) {
                            $cls .= self::classLiteral($e, $unicode);
                        } else {
                            throw new UnsupportedRegexException('filetype: 字符类里的转义不支持');
                        }
                        break;
                    case $c === 0x5D: // ]
                        $inClass = false;
                        if ($cls === '') {
                            throw new UnsupportedRegexException('filetype: 空字符类');
                        }
                        $out .= ($classNegated ? '[^' : '[') . $cls . ']';
                        $last = 0x5D;
                        break;
                    case $c === 0x5B: // [
                        throw new UnsupportedRegexException('filetype: 嵌套字符类');
                    case $c === 0x26: // &
                        if ($i + 1 < $n && $rs[$i + 1] === 0x26) {
                            throw new UnsupportedRegexException('filetype: 字符类交集');
                        }
                        $cls .= self::classLiteral($c, $unicode);
                        break;
                    case $c === 0x2D: // - 保留为范围运算符
                        $cls .= '-';
                        break;
                    default:
                        $cls .= self::classLiteral($c, $unicode);
                }
                continue;
            }

            switch (true) {
                case $c === 0x5C: // 反斜杠
                    if ($i + 1 >= $n) {
                        throw new \RuntimeException('filetype: 正则以反斜杠结尾: ' . $pattern);
                    }
                    $i++;
                    $e = $rs[$i];
                    $haveAtom = true;
                    if ($e === 0x78) { // x
                        [$v, $i] = self::hexEscape($rs, $i, 2, $pattern);
                        $out .= self::literal($v, $unicode);
                        $last = 0x30;
                    } elseif ($e === 0x75) { // u
                        [$v, $i] = self::hexEscape($rs, $i, 4, $pattern);
                        $out .= self::literal($v, $unicode);
                        $last = 0x7D;
                    } elseif ($e === 0x73) { // s
                        $out .= '[\x20\x09\x0A\x0B\x0C\x0D]';
                        $last = 0x5D;
                    } elseif ($e === 0x53) { // S
                        $out .= '[^\x20\x09\x0A\x0B\x0C\x0D]';
                        $last = 0x5D;
                    } elseif ($e === 0x62) { // b
                        // Java 的 \b 按 Character.isLetterOrDigit 判定单词字符（含 Latin-1 字母），PCRE 的 \b 只认 ASCII。
                        // 只支持出现在整条正则末尾、紧跟在 ASCII 单词字符之后的情形，此时等价于「后面不是单词字符或已到末尾」
                        if ($i + 1 !== $n || $out === '' || !(self::isAsciiLetterOrDigit($last) || $last === 0x5F)) {
                            throw new UnsupportedRegexException('filetype: \b 只支持在正则末尾');
                        }
                        $nonWord = $unicode
                            ? '[^0-9A-Za-z_\x{AA}\x{B5}\x{BA}\x{C0}-\x{D6}\x{D8}-\x{F6}\x{F8}-\x{FF}]'
                            : '[^0-9A-Za-z_\xAA\xB5\xBA\xC0-\xD6\xD8-\xF6\xF8-\xFF]';
                        $out .= '(?:\z|' . $nonWord . ')';
                        $hasAnchor = true;
                        $last = 0x29;
                    } elseif ($e === 0x41 || $e === 0x7A) { // A z
                        $out .= '\\' . chr($e);
                        $hasAnchor = true;
                        $last = $e;
                    } elseif ($e === 0x64) { // d
                        $out .= '[0-9]';
                        $last = 0x64;
                    } elseif ($e === 0x44) { // D
                        $out .= '[^0-9]';
                        $last = 0x44;
                    } elseif ($e === 0x77) { // w
                        $out .= '[A-Za-z0-9_]';
                        $last = 0x77;
                    } elseif ($e === 0x57) { // W
                        $out .= '[^A-Za-z0-9_]';
                        $last = 0x57;
                    } elseif ($e === 0x6E || $e === 0x72 || $e === 0x74 || $e === 0x66) { // n r t f
                        $out .= self::literal(['n' => 0x0A, 'r' => 0x0D, 't' => 0x09, 'f' => 0x0C][chr($e)], $unicode);
                        $last = $e;
                    } elseif ($e < 0x80 && !self::isAsciiLetterOrDigit($e)) {
                        $out .= self::literal($e, $unicode);
                        $last = $e;
                    } else {
                        // 反向引用 \1、\Z、\p{..}、\Q..\E 等
                        throw new UnsupportedRegexException('filetype: 转义不支持');
                    }
                    break;
                case $c === 0x28: // (
                    if ($i + 1 < $n && $rs[$i + 1] === 0x3F) {
                        // 只支持 (?:...) 与 (?flags)
                        if ($i + 2 < $n && $rs[$i + 2] === 0x3A) {
                            $depth++;
                            $out .= '(?:';
                            $i += 2;
                        } else {
                            $end = $i + 2;
                            while ($end < $n && $rs[$end] !== 0x29) {
                                $end++;
                            }
                            $flagCps = array_slice($rs, $i + 2, $end - ($i + 2));
                            if ($end >= $n || $flagCps === []) {
                                throw new UnsupportedRegexException('filetype: 内联标志不支持');
                            }
                            $flagStr = StringUtils::fromCodePoints($flagCps);
                            if (trim($flagStr, 'is') !== '') {
                                throw new UnsupportedRegexException('filetype: 内联标志不支持');
                            }
                            if (str_contains($flagStr, 's')) {
                                $dotAll = true;
                            }
                            if (str_contains($flagStr, 'i')) {
                                $out .= '(?i)';
                            }
                            $i = $end;
                        }
                    } else {
                        $depth++;
                        $out .= '(';
                    }
                    break;
                case $c === 0x29: // )
                    if ($depth === 0) {
                        throw new \RuntimeException('filetype: 正则括号不匹配: ' . $pattern);
                    }
                    $depth--;
                    $haveAtom = true;
                    $out .= ')';
                    $last = 0x29;
                    break;
                case $c === 0x2A || $c === 0x2B || $c === 0x3F: // * + ?
                    $out .= chr($c);
                    $last = $c;
                    if ($i + 1 < $n) {
                        if ($rs[$i + 1] === 0x3F) {
                            $out .= '?';
                            $i++;
                        } elseif ($rs[$i + 1] === 0x2B) {
                            throw new UnsupportedRegexException('filetype: 占有量词');
                        }
                    }
                    break;
                case $c === 0x7B: // {
                    $rest = StringUtils::fromCodePoints(array_slice($rs, $i));
                    if (preg_match('/\A\{([0-9]+)(,([0-9]*))?\}/', $rest, $m) !== 1 || !$haveAtom) {
                        throw new \RuntimeException('filetype: 正则量词非法: ' . $pattern);
                    }
                    if (strlen($m[1]) > 9 || strlen($m[3] ?? '') > 9) {
                        throw new UnsupportedRegexException('filetype: 重复次数过大');
                    }
                    $lo = (int) $m[1];
                    $hasComma = ($m[2] ?? '') !== '';
                    $open = $hasComma && ($m[3] ?? '') === '';
                    $hi = $hasComma && !$open ? (int) ($m[3] ?? 0) : $lo;
                    $i += strlen($m[0]) - 1;
                    $lazy = '';
                    if ($i + 1 < $n) {
                        if ($rs[$i + 1] === 0x3F) {
                            $lazy = '?';
                            $i++;
                        } elseif ($rs[$i + 1] === 0x2B) {
                            throw new UnsupportedRegexException('filetype: 占有量词');
                        }
                    }
                    if ($lo > self::REPEAT_LIMIT || $hi > self::REPEAT_LIMIT || $hi < $lo) {
                        throw new UnsupportedRegexException('filetype: 重复次数不支持');
                    }
                    if (!$hasComma) {
                        $out .= '{' . $lo . '}';
                    } elseif ($open) {
                        $out .= '{' . $lo . ',}' . $lazy;
                    } else {
                        $out .= '{' . $lo . ',' . $hi . '}' . $lazy;
                    }
                    $last = 0x7D;
                    break;
                case $c === 0x5B: // [
                    $haveAtom = true;
                    $inClass = true;
                    $cls = '';
                    $classNegated = false;
                    if ($i + 1 < $n && $rs[$i + 1] === 0x5E) {
                        $classNegated = true;
                        $i++;
                    }
                    break;
                case $c === 0x2E: // .
                    $haveAtom = true;
                    if ($dotAll) {
                        $out .= $unicode ? '[\x{0}-\x{10FFFF}]' : '[\x00-\xFF]';
                        $last = 0x2E;
                    } else {
                        $out .= $unicode ? '[^\n\r\x{85}\x{2028}\x{2029}]' : '[^\n\r\x85]';
                        $last = 0x5D;
                    }
                    break;
                case $c === 0x7C: // |
                    $out .= '|';
                    $last = $c;
                    break;
                case $c === 0x5E: // ^
                    $out .= '\A';
                    $hasAnchor = true;
                    $last = $c;
                    break;
                case $c === 0x24: // $
                    $out .= '\z';
                    $hasAnchor = true;
                    $last = $c;
                    break;
                default:
                    $haveAtom = true;
                    $out .= self::literal($c, $unicode);
                    $last = $c < 0x80 ? $c : 0x80;
            }
        }
        if ($inClass || $depth !== 0) {
            throw new \RuntimeException('filetype: 正则括号不匹配: ' . $pattern);
        }

        return [$out, $hasAnchor];
    }
}
