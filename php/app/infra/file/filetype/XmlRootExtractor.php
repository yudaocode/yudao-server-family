<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 XmlRootExtractor：Java 用 JDK 内置 Xerces SAX 解析器（开启命名空间、实体解析器返回空），
 * 读到第一个 startElement 就中止，取其 (namespaceURI, localName)。解析器在序言里遇到任何致命错误
 * （格式错误的声明、序言里的文本、未绑定的前缀、重复属性等）都不会产生根元素，结果为空。
 *
 * 这里手写序言与根元素起始标签的解析（见 XmlScanner），错误条件按 Xerces 的行为取舍；
 * 本类负责字符集处理：BOM、无 BOM 的 UTF-16、`encoding` 声明对 UTF-8 与单字节编码的区分。
 */
final class XmlRootExtractor
{
    public const int UTF8 = 0;

    public const int UTF16LE = 1;

    public const int UTF16BE = 2;

    public const int LATIN1 = 3;

    private const string DECL_ENCODING_PEEK = '/\A<\?xml[ \t\r\n]+version[ \t\r\n]*=[ \t\r\n]*(?:"[^"]*"|\'[^\']*\')'
        . '[ \t\r\n]+encoding[ \t\r\n]*=[ \t\r\n]*["\']([A-Za-z][A-Za-z0-9._-]*)["\']/';

    /**
     * encoding 声明里按「ASCII 兼容、逐字节处理」对待的已知编码（Java 都支持）：
     * 根元素名等 ASCII 内容不受影响，非 ASCII 字节通常只出现在注释、属性值里。
     */
    private const array SINGLE_BYTE_ENCODINGS = [
        'us-ascii', 'ascii', 'latin1', 'iso-latin-1', 'l1', 'cp1252', 'cp1251', 'cp1250', 'koi8-r', 'koi8-u', 'gbk', 'gb2312',
        'gb18030', 'big5', 'shift_jis', 'shift-jis', 'sjis', 'euc-jp', 'euc-kr', 'windows-31j', 'ms932',
    ];

    private const array MULTI_BYTE_ENCODINGS = [
        'gbk', 'gb2312', 'gb18030', 'big5', 'shift_jis', 'shift-jis', 'sjis', 'euc-jp', 'euc-kr', 'windows-31j', 'ms932',
    ];

    /**
     * XmlRootExtractor.extractRootElement(byte[])：字符转换失败时把数据截成一半重试，直到没有非法字符或数据耗尽。
     * 取不到根元素返回 null，否则返回 [命名空间, 本地名]。
     *
     * @return array{0: string, 1: string}|null
     */
    public static function extract(string $data): ?array
    {
        while (true) {
            try {
                return self::extractOnce($data);
            } catch (XmlParseException $e) {
                if (!$e->malformed) {
                    return null;
                }
                $newLen = intdiv(strlen($data), 2);
                if ($newLen % 2 === 1) {
                    $newLen--;
                }
                if ($newLen <= 0) {
                    return null;
                }
                $data = substr($data, 0, $newLen);
            }
        }
    }

    private static function isMultiByteEncoding(string $enc): bool
    {
        return in_array($enc, self::MULTI_BYTE_ENCODINGS, true);
    }

    private static function isSingleByteEncoding(string $enc): bool
    {
        return str_starts_with($enc, 'iso-8859-') || str_starts_with($enc, 'windows-125') || str_starts_with($enc, 'iso8859-')
            || in_array($enc, self::SINGLE_BYTE_ENCODINGS, true);
    }

    /**
     * 近似解码 GBK、Big5、Shift_JIS、EUC 系列：前导字节加合法尾字节得到一个汉字（取 U+4E00，它是合法的名字字符；
     * 非 Shift_JIS 的 A1-A9 前导字节是符号区，取 U+2022），其余高位字节不合法，得到 U+FFFD。
     * 根元素与声明都是 ASCII，只有名字里夹杂的高位字节会受影响。
     *
     * @return list<int>
     */
    private static function decodeMultiByte(string $body, string $enc): array
    {
        $shiftJis = in_array($enc, ['shift_jis', 'shift-jis', 'sjis', 'windows-31j', 'ms932'], true);
        $n = strlen($body);
        $out = [];
        for ($i = 0; $i < $n; $i++) {
            $b = ord($body[$i]);
            if ($b < 0x80) {
                $out[] = $b;

                continue;
            }
            $lead = $b >= 0x81 && $b <= 0xFE;
            if ($shiftJis) {
                $lead = ($b >= 0x81 && $b <= 0x9F) || ($b >= 0xE0 && $b <= 0xFC);
            }
            if ($lead && $i + 1 < $n) {
                $t = ord($body[$i + 1]);
                if ($t >= 0x40 && $t !== 0x7F && $t !== 0xFF) {
                    // 前导字节 A1-A9 是符号区（标点、制表符等），不是名字字符
                    $out[] = !$shiftJis && $b >= 0xA1 && $b <= 0xA9 ? 0x2022 : 0x4E00;
                    $i++;

                    continue;
                }
            }
            $out[] = 0xFFFD;
        }

        return $out;
    }

    /**
     * 前 4 个字节是否是 UCS-4（含 BOM）或 EBCDIC 的 `<?xm` 开头。
     */
    private static function isUcs4Start(string $d): bool
    {
        if (strlen($d) < 4) {
            return false;
        }

        return in_array(substr($d, 0, 4), [
            "\x00\x00\x00\x3C", "\x3C\x00\x00\x00", "\x00\x00\x3C\x00", "\x00\x3C\x00\x00",
            "\x00\x00\xFE\xFF", "\xFF\xFE\x00\x00", "\x4C\x6F\xA7\x94",
        ], true);
    }

    /**
     * @return array{0: string, 1: string}
     */
    private static function extractOnce(string $data): array
    {
        $kind = self::UTF8;
        $body = $data;
        $head4 = substr($data, 0, 4);
        if (self::isUcs4Start($data)) {
            // UCS-4 / EBCDIC 起始字节：不支持
            throw new XmlParseException();
        }
        if (str_starts_with($data, "\xEF\xBB\xBF")) {
            $body = substr($data, 3);
        } elseif (str_starts_with($data, "\xFE\xFF")) {
            $kind = self::UTF16BE;
            $body = substr($data, 2);
        } elseif (str_starts_with($data, "\xFF\xFE")) {
            $kind = self::UTF16LE;
            $body = substr($data, 2);
        } elseif ($head4 === "\x00\x3C\x00\x3F") {
            $kind = self::UTF16BE;
        } elseif ($head4 === "\x3C\x00\x3F\x00") {
            $kind = self::UTF16LE;
        }

        $declEnc = '';
        if ($kind === self::UTF8) {
            if (preg_match(self::DECL_ENCODING_PEEK, substr($body, 0, 300), $m) === 1) {
                $declEnc = strtolower($m[1]);
                if (self::isSingleByteEncoding($declEnc)) {
                    $kind = self::LATIN1;
                }
            }
        }

        $badTail = false;
        $r = [];
        switch ($kind) {
            case self::UTF16LE:
            case self::UTF16BE:
                if (strlen($body) % 2 === 1) {
                    // UTF16Reader 读到奇数个字节会抛 CharConversionException（Tika 随后把数据截半重试）
                    throw new XmlParseException(true);
                }
                $units = $body === '' ? [] : unpack($kind === self::UTF16LE ? 'v*' : 'n*', $body);
                $u = $units === false ? [] : array_values($units);
                $n = count($u);
                for ($i = 0; $i < $n; $i++) {
                    $c = $u[$i];
                    if ($c >= 0xD800 && $c < 0xDC00 && $i + 1 < $n && $u[$i + 1] >= 0xDC00 && $u[$i + 1] < 0xE000) {
                        $r[] = (($c - 0xD800) << 10) + ($u[$i + 1] - 0xDC00) + 0x10000;
                        $i++;
                    } elseif ($c >= 0xD800 && $c < 0xE000) {
                        // 孤立的代理项：UTF16Reader 抛 CharConversionException，与 UTF-8 的惰性规则一致
                        if (count($r) < 5) {
                            throw new XmlParseException(true);
                        }
                        $badTail = true;
                        break;
                    } else {
                        $r[] = $c;
                    }
                }
                break;
            case self::LATIN1:
                if (self::isMultiByteEncoding($declEnc)) {
                    $r = self::decodeMultiByte($body, $declEnc);
                } elseif ($body !== '') {
                    $bytes = unpack('C*', $body);
                    $r = $bytes === false ? [] : array_values($bytes);
                }
                break;
            default:
                if ($body === '' || mb_check_encoding($body, 'UTF-8')) {
                    $r = JavaStrings::codePoints($body);
                    break;
                }
                $lenient = $declEnc !== '' && $declEnc !== 'utf-8';
                $n = strlen($body);
                for ($i = 0; $i < $n;) {
                    $size = 1;
                    $c = JavaStrings::decodeRune($body, $i, $size);
                    if ($c === 0xFFFD && $size <= 1) {
                        if ($lenient) {
                            // 声明的编码不是严格的 "UTF-8"（例如 utf8）时 Xerces 用 InputStreamReader，非法字节变成 U+FFFD
                            $r[] = 0xFFFD;
                            $i++;

                            continue;
                        }
                        // 解码是惰性的：非法字节之前的内容照常解析，只有解析推进到这里才抛 CharConversionException；
                        // 但前 4 个字符是编码探测时一次读完的，非法字节落在其中（含紧跟其后的第 5 个字符位置）会立即失败
                        if (count($r) < 5) {
                            throw new XmlParseException(true);
                        }
                        $badTail = true;
                        break;
                    }
                    $r[] = $c;
                    $i += $size;
                }
        }

        return (new XmlScanner($r, $kind, $badTail))->parse();
    }
}
