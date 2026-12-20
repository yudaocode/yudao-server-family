<?php

declare(strict_types=1);

namespace app\framework\web\binding;

use app\framework\web\Charsets;
use app\framework\web\json\JsonBody;

/**
 * multipart 部件的 Content-Disposition（同 Go `web/disposition.go`、`web/spring_disposition.go`，用例来自 Tomcat 10.1.55
 * 与 Spring 6.2.19 实跑）：
 * - formDataPart：Tomcat FileUploadBase#getFieldName、#getFileName 认定表单部件、字段名与是否文件；
 * - springDispositionValid：Spring ContentDisposition#parse 会不会抛异常（StandardMultipartHttpServletRequest 对每个
 *   表单部件解析，失败时整个请求按 MultipartException）；
 * - springFilename：ContentDisposition#parse(header).getFilename()，即 MultipartFile#getOriginalFilename()。
 *
 * 字符集只支持 UTF-8、ISO-8859-1、US-ASCII（Charsets），其它字符集（如 GBK）保留原值，Java 能解码（php/AGENTS.md
 * 第 13 节，同 Go）。
 */
final class MultipartDisposition
{
    private const string SPRING_BASE64_WORD = '/=\?([0-9a-zA-Z_-]+)\?B\?([+\/0-9a-zA-Z]+=*)\?=/';
    private const string SPRING_QP_WORD = '/=\?([0-9a-zA-Z_-]+)\?Q\?([!->@-~]+)\?=/';

    /**
     * Tomcat FileUploadBase#getFieldName、#getFileName：只有以 `form-data` 开头（不区分大小写，前缀匹配）且带有值的
     * `name` 参数的部件是表单部件，否则返回 null（Tomcat 跳过，不计部件数）；名称按 String#trim；带 `filename` 参数
     * （包括没有值、空值）时是文件部件，文件名同样 trim。
     *
     * @return array{name: string, filename: string, isFile: bool}|null
     */
    public static function formDataPart(string $disposition): ?array
    {
        if (strncasecmp($disposition, 'form-data', 9) !== 0) {
            return null;
        }
        $params = self::tomcatParams($disposition);
        $name = $params['name'] ?? null;
        if ($name === null) {
            return null;
        }
        $isFile = array_key_exists('filename', $params);
        $filename = $params['filename'] ?? null;

        return [
            'name' => JsonBody::javaTrim($name),
            'filename' => $filename === null ? '' : JsonBody::javaTrim($filename),
            'isFile' => $isFile,
        ];
    }

    /**
     * Tomcat ParameterParser#parse(text, ';')，setLowerCaseNames(true)：
     * - 名称到 `=` 或 `;` 为止，值到不在引号内的 `;` 为止（`\` 转义引号，但转义符原样保留）；
     * - 名称、值都按 Character#isWhitespace 去掉首尾空白，值首尾都是 `"` 时去掉这对引号；空串视为没有值（null）；
     * - 名称以 `*` 结尾时按 RFC 2231 解码值并去掉 `*`，否则按 RFC 2047 解码值；字符集不支持时保留原值；
     * - 名称转小写，同名参数后出现的覆盖先出现的；没有 `=` 的名称值为 null（键存在）。
     *
     * 文本先按 Go 的方式整理成码位（非法字节各为一个 U+FFFD）。
     *
     * @return array<string, ?string>
     */
    public static function tomcatParams(string $text): array
    {
        $chars = mb_str_split(Charsets::scrubPerByte($text), 1, 'UTF-8');
        $count = count($chars);
        $params = [];
        $token = static function (int $i1, int $i2, bool $quoted) use ($chars): ?string {
            while ($i1 < $i2 && self::javaWhitespace($chars[$i1])) {
                $i1++;
            }
            while ($i2 > $i1 && self::javaWhitespace($chars[$i2 - 1])) {
                $i2--;
            }
            if ($quoted && $i2 - $i1 >= 2 && $chars[$i1] === '"' && $chars[$i2 - 1] === '"') {
                $i1++;
                $i2--;
            }

            return $i2 <= $i1 ? null : implode('', array_slice($chars, $i1, $i2 - $i1));
        };
        for ($pos = 0; $pos < $count;) {
            $start = $pos;
            while ($pos < $count && $chars[$pos] !== '=' && $chars[$pos] !== ';') {
                $pos++;
            }
            $name = $token($start, $pos, false);
            $value = null;
            if ($pos < $count && $chars[$pos] === '=') {
                $pos++;
                $start = $pos;
                $quoted = false;
                $escaped = false;
                while ($pos < $count) {
                    $char = $chars[$pos];
                    if (!$quoted && $char === ';') {
                        break;
                    }
                    if (!$escaped && $char === '"') {
                        $quoted = !$quoted;
                    }
                    $escaped = !$escaped && $char === '\\';
                    $pos++;
                }
                $value = $token($start, $pos, true);
                if ($value !== null) {
                    $decoded = $name !== null && str_ends_with($name, '*') ? self::rfc2231Decode($value) : self::mimeDecodeText($value);
                    if ($decoded !== null) {
                        $value = $decoded;
                    }
                }
            }
            if ($pos < $count && $chars[$pos] === ';') {
                $pos++;
            }
            if ($name !== null) {
                $key = str_ends_with($name, '*') ? substr($name, 0, -1) : $name;
                $params[mb_strtolower($key, 'UTF-8')] = $value;
            }
        }

        return $params;
    }

    /**
     * RFC2231Utility#decodeText：`字符集'语言'百分号编码`；没有两个 `'` 时原样返回。百分号后的非十六进制字符按 0 处理，
     * 结尾不完整的 `%` 序列丢弃，其它字符取 UTF-16 码元的低 8 位。字符集不支持时返回 null，调用方保留原值。
     */
    public static function rfc2231Decode(string $text): ?string
    {
        $first = strpos($text, "'");
        if ($first === false) {
            return $text;
        }
        $second = strpos($text, "'", $first + 1);
        if ($second === false) {
            return $text;
        }
        $units = self::utf16Units(substr($text, $second + 1));
        $count = count($units);
        $data = '';
        for ($i = 0; $i < $count;) {
            $unit = $units[$i];
            $i++;
            if ($unit !== 0x25) {
                $data .= chr($unit & 0xFF);
                continue;
            }
            if ($i > $count - 2) {
                break;
            }
            $data .= chr((self::hexNibble($units[$i]) << 4) | self::hexNibble($units[$i + 1]));
            $i += 2;
        }

        return Charsets::decode($data, substr($text, 0, $first));
    }

    /**
     * Tomcat MimeUtility#decodeText：含 `=?` 时按空白（空格、制表、回车、换行）切词，`=?` 开头的词按 RFC 2047 解码；
     * 相邻两个编码字之间的空白丢弃，其它空白保留。编码字格式不对时当普通词；编码或字符集不支持、解码失败时返回 null，
     * 调用方保留整个原值。
     */
    public static function mimeDecodeText(string $text): ?string
    {
        if (!str_contains($text, '=?')) {
            return $text;
        }
        $out = '';
        $length = strlen($text);
        $startSpace = -1;
        $endSpace = -1;
        $previousEncoded = false;
        for ($offset = 0; $offset < $length;) {
            if (self::isMimeSpace($text[$offset])) {
                $startSpace = $offset;
                while ($offset < $length) {
                    if (!self::isMimeSpace($text[$offset])) {
                        $endSpace = $offset;
                        break;
                    }
                    $offset++;
                }
                continue;
            }
            $wordStart = $offset;
            while ($offset < $length && !self::isMimeSpace($text[$offset])) {
                $offset++;
            }
            $word = substr($text, $wordStart, $offset - $wordStart);
            if (str_starts_with($word, '=?')) {
                $decoded = self::decodeEncodedWord($word);
                if ($decoded === false) {
                    return null;
                }
                if ($decoded !== null) {
                    if (!$previousEncoded && $startSpace !== -1) {
                        $out .= substr($text, $startSpace, $endSpace - $startSpace);
                        $startSpace = -1;
                    }
                    $previousEncoded = true;
                    $out .= $decoded;
                    continue;
                }
            }
            if ($startSpace !== -1) {
                $out .= substr($text, $startSpace, $endSpace - $startSpace);
                $startSpace = -1;
            }
            $previousEncoded = false;
            $out .= $word;
        }

        return $out;
    }

    /**
     * Spring 6.2.19 ContentDisposition#parse 能否解析（只判断会抛异常的情形，不取值）：
     * - 按不在引号内的 `;` 切分（`\` 转义引号），各段 String#trim 后跳过空段；类型之后的每一段必须含 `=`；
     * - 值以 `"` 开头时必须还有结尾的 `"`（`x="` 截取越界）；
     * - `size` 必须是 Long#parseLong 能解析的整数；
     * - `filename*` 带 `字符集'语言'` 时字符集只能是 UTF-8 或 ISO-8859-1，值里只能有 RFC 5987 attr-char 和 `%` 加两个
     *   Integer#parseInt(16) 能解析的字符；
     * - 先于 `filename*` 出现的 `filename` 以 `=?` 开头时按编码字检查：Base64 按 java.util.Base64 的填充规则，
     *   quoted-printable 的 `=` 之后必须是两个十六进制字符；字符集名首字符须是字母或数字。
     *
     * 编码字的字符集名合法而 JDK 不支持时 Java 同样报错，这里按支持处理（同 Go）。
     */
    public static function springDispositionValid(string $header): bool
    {
        $filenameSet = false;
        foreach (array_slice(self::springTokenize($header), 1) as $part) {
            $eq = strpos($part, '=');
            if ($eq === false) {
                return false;
            }
            $attribute = strtolower(substr($part, 0, $eq));
            $value = substr($part, $eq + 1);
            if (str_starts_with($value, '"') && str_ends_with($part, '"')) {
                if ($eq + 2 > strlen($part) - 1) {
                    return false;
                }
                $value = substr($part, $eq + 2, strlen($part) - 1 - ($eq + 2));
            }
            if ($attribute === 'filename*') {
                if (!self::rfc5987Valid($value)) {
                    return false;
                }
                $filenameSet = true;
            } elseif ($attribute === 'filename' && !$filenameSet) {
                if (str_starts_with($value, '=?') && !self::encodedWordsValid($value)) {
                    return false;
                }
                $filenameSet = true;
            } elseif ($attribute === 'size' && !self::javaLongValid($value)) {
                return false;
            }
        }

        return true;
    }

    /**
     * ContentDisposition#parse(header).getFilename()（调用方已按 springDispositionValid 确认能解析）：
     * - 属性名只按 ASCII 转小写，只认 `filename*` 与 `filename`；值以 `"` 开头且整段以 `"` 结尾时去掉这对引号，否则从
     *   `=` 之后原样取，值不 trim；
     * - `filename*` 总是覆盖之前的文件名（RFC 5987 解码）；`filename` 只在还没有文件名时取：以 `=?` 开头时按编码字解码
     *   （先找 Base64 编码字，没有再找 quoted-printable 编码字，只拼接编码字本身），否则含 `\` 时按引号对解码，再否则原样；
     * - 都没有时返回 null（Spring 把这个部件当参数，不是 MultipartFile）。
     */
    public static function springFilename(string $header): ?string
    {
        $filename = null;
        foreach (array_slice(self::springTokenize($header), 1) as $part) {
            $eq = strpos($part, '=');
            if ($eq === false) {
                continue;
            }
            $attribute = strtolower(substr($part, 0, $eq));
            $value = substr($part, $eq + 1);
            if (str_starts_with($value, '"') && str_ends_with($part, '"') && $eq + 2 <= strlen($part) - 1) {
                $value = substr($part, $eq + 2, strlen($part) - 1 - ($eq + 2));
            }
            if ($attribute === 'filename*') {
                $filename = self::springRfc5987($value);
            } elseif ($attribute === 'filename' && $filename === null) {
                $filename = match (true) {
                    str_starts_with($value, '=?') => self::springEncodedWords($value),
                    str_contains($value, '\\') => self::springQuotedPairs($value),
                    default => $value,
                };
            }
        }

        return $filename;
    }

    /**
     * ContentDisposition#tokenize：第一段是类型，其余按不在引号内的 `;` 切分并 trim，空段跳过。
     *
     * @return list<string>
     */
    private static function springTokenize(string $header): array
    {
        $index = strpos($header, ';');
        if ($index === false) {
            return [JsonBody::javaTrim($header)];
        }
        $parts = [JsonBody::javaTrim(substr($header, 0, $index))];
        $length = strlen($header);
        while ($index < $length) {
            $next = $index + 1;
            $quoted = false;
            $escaped = false;
            while ($next < $length) {
                $char = $header[$next];
                if ($char === ';' && !$quoted) {
                    break;
                }
                if (!$escaped && $char === '"') {
                    $quoted = !$quoted;
                }
                $escaped = !$escaped && $char === '\\';
                $next++;
            }
            $part = JsonBody::javaTrim(substr($header, $index + 1, $next - $index - 1));
            if ($part !== '') {
                $parts[] = $part;
            }
            $index = $next;
        }

        return $parts;
    }

    /**
     * `filename*` 的值能否解码（ContentDisposition#parse 的 filename* 分支与 decodeRfc5987Filename）。
     */
    private static function rfc5987Valid(string $value): bool
    {
        $encoded = $value;
        $first = strpos($value, "'");
        if ($first !== false) {
            $second = strpos($value, "'", $first + 1);
            if ($second !== false) {
                $family = Charsets::family(JsonBody::javaTrim(substr($value, 0, $first)));
                if ($family !== 'UTF-8' && $family !== 'ISO-8859-1') {
                    return false;
                }
                $encoded = substr($value, $second + 1);
            }
        }
        $length = strlen($encoded);
        for ($i = 0; $i < $length;) {
            $byte = $encoded[$i];
            if (self::rfc5987AttrChar($byte)) {
                $i++;
            } elseif ($byte === '%' && $i < $length - 2) {
                if (self::javaHexByte(substr($encoded, $i + 1, 2)) === null) {
                    return false;
                }
                $i += 3;
            } else {
                return false;
            }
        }

        return true;
    }

    /**
     * ContentDisposition#decodeRfc5987Filename：`字符集'语言'编码文本`（字符集 trim 后只有 UTF-8、ISO-8859-1），没有两个
     * `'` 时整个值按 US-ASCII。`%XX` 按 Integer#parseInt(16) 取低 8 位（`%-1` 得到 0xFF），最后按字符集解码。
     */
    private static function springRfc5987(string $value): string
    {
        $charset = 'US-ASCII';
        $encoded = $value;
        $first = strpos($value, "'");
        if ($first !== false) {
            $second = strpos($value, "'", $first + 1);
            if ($second !== false) {
                $charset = Charsets::family(JsonBody::javaTrim(substr($value, 0, $first))) ?? '';
                $encoded = substr($value, $second + 1);
            }
        }
        $data = '';
        $length = strlen($encoded);
        for ($i = 0; $i < $length;) {
            if ($encoded[$i] === '%' && $i < $length - 2) {
                $data .= chr((self::javaHexByte(substr($encoded, $i + 1, 2)) ?? 0) & 0xFF);
                $i += 3;
                continue;
            }
            $data .= $encoded[$i];
            $i++;
        }

        return Charsets::decode($data, $charset) ?? '';
    }

    /**
     * 以 `=?` 开头的 filename：先找 Base64 编码字，没有再找 quoted-printable 编码字，都没有时原样取值。
     */
    private static function encodedWordsValid(string $value): bool
    {
        if (preg_match_all(self::SPRING_BASE64_WORD, $value, $words, PREG_SET_ORDER) > 0) {
            foreach ($words as $word) {
                if (!self::javaCharsetName($word[1]) || !self::javaBase64Valid($word[2])) {
                    return false;
                }
            }

            return true;
        }
        preg_match_all(self::SPRING_QP_WORD, $value, $words, PREG_SET_ORDER);
        foreach ($words as $word) {
            if (!self::javaCharsetName($word[1])) {
                return false;
            }
            $text = $word[2];
            $length = strlen($text);
            for ($i = 0; $i < $length; $i++) {
                if ($text[$i] === '=' && $i < $length - 2) {
                    if (self::hexValue($text[$i + 1]) < 0 || self::hexValue($text[$i + 2]) < 0) {
                        return false;
                    }
                    $i += 2;
                }
            }
        }

        return true;
    }

    /**
     * 以 `=?` 开头的 filename：Base64 编码字全部解码后拼接；没有时 quoted-printable 编码字（`_` 为空格，`=XX` 为一个字节，
     * 末尾不足两个字符的 `=` 原样）全部解码后拼接；都没有时原值。任一编码字的字符集不支持时返回原值。
     */
    private static function springEncodedWords(string $value): string
    {
        $out = '';
        if (preg_match_all(self::SPRING_BASE64_WORD, $value, $words, PREG_SET_ORDER) > 0) {
            foreach ($words as $word) {
                $data = self::base64Decode(rtrim($word[2], '='), false);
                $decoded = $data === null ? null : Charsets::decode($data, $word[1]);
                if ($decoded === null) {
                    return $value;
                }
                $out .= $decoded;
            }

            return $out;
        }
        if (preg_match_all(self::SPRING_QP_WORD, $value, $words, PREG_SET_ORDER) === 0) {
            return $value;
        }
        foreach ($words as $word) {
            $text = $word[2];
            $length = strlen($text);
            $data = '';
            for ($i = 0; $i < $length;) {
                if ($text[$i] === '_') {
                    $data .= ' ';
                    $i++;
                } elseif ($text[$i] === '=' && $i < $length - 2) {
                    $data .= chr(((self::hexValue($text[$i + 1]) << 4) | self::hexValue($text[$i + 2])) & 0xFF);
                    $i += 3;
                } else {
                    $data .= $text[$i];
                    $i++;
                }
            }
            $decoded = Charsets::decode($data, $word[1]);
            if ($decoded === null) {
                return $value;
            }
            $out .= $decoded;
        }

        return $out;
    }

    /**
     * ContentDisposition#decodeQuotedPairs：`\"`、`\\` 去掉反斜杠，`\` 加其它字符原样，末尾的 `\` 保留。
     */
    private static function springQuotedPairs(string $value): string
    {
        $out = '';
        $length = strlen($value);
        for ($i = 0; $i < $length; $i++) {
            if ($value[$i] === '\\' && $i + 1 < $length) {
                $i++;
                if ($value[$i] !== '"' && $value[$i] !== '\\') {
                    $out .= '\\';
                }
            }
            $out .= $value[$i];
        }

        return $out;
    }

    /**
     * MimeUtility#decodeWord：`=?字符集?B 或 Q?编码文本?=`，`?=` 之后的字符忽略。格式不对时返回 null（当普通词）；
     * 编码、字符集不支持或解码失败时返回 false（Java 的 Base64 非法是未捕获的 IllegalArgumentException，同 Go 按不支持处理）。
     */
    private static function decodeEncodedWord(string $word): string|false|null
    {
        $charsetEnd = strpos($word, '?', 2);
        if ($charsetEnd === false) {
            return null;
        }
        $encodingEnd = strpos($word, '?', $charsetEnd + 1);
        if ($encodingEnd === false) {
            return null;
        }
        $textEnd = strpos($word, '?=', $encodingEnd + 1);
        if ($textEnd === false) {
            return null;
        }
        $encoded = substr($word, $encodingEnd + 1, $textEnd - $encodingEnd - 1);
        if ($encoded === '') {
            return '';
        }
        $data = match (substr($word, $charsetEnd + 1, $encodingEnd - $charsetEnd - 1)) {
            'B' => self::base64Decode($encoded, strlen($encoded) % 4 === 0),
            'Q' => self::quotedPrintableDecode($encoded),
            default => null,
        };
        if ($data === null) {
            return false;
        }
        $charset = strtolower(substr($word, 2, $charsetEnd - 2));
        $charset = match ($charset) {
            'utf-8', 'utf8' => 'utf-8',
            // MimeUtility 的 MIME2JAVA 把 us-ascii 映射成 ISO-8859-1
            'us-ascii', 'x-us-ascii' => 'iso-8859-1',
            default => $charset,
        };

        return Charsets::decode($data, $charset) ?? false;
    }

    /**
     * Tomcat QuotedPrintableDecoder：`_` 为空格，`=XX` 为一个字节，`=\r\n` 为软换行；非 ASCII 字符先按 US-ASCII 编码成
     * `?`。格式不对时返回 null。
     */
    private static function quotedPrintableDecode(string $text): ?string
    {
        $data = preg_replace('/[\x{80}-\x{10FFFF}]/u', '?', $text) ?? $text;
        $length = strlen($data);
        $out = '';
        for ($i = 0; $i < $length;) {
            $char = $data[$i];
            $i++;
            if ($char === '_') {
                $out .= ' ';
                continue;
            }
            if ($char !== '=') {
                $out .= $char;
                continue;
            }
            if ($i + 1 >= $length) {
                return null;
            }
            $b1 = $data[$i];
            $b2 = $data[$i + 1];
            $i += 2;
            if ($b1 === "\r") {
                if ($b2 !== "\n") {
                    return null;
                }
                continue;
            }
            $h1 = self::hexValue($b1);
            $h2 = self::hexValue($b2);
            if ($h1 < 0 || $h2 < 0) {
                return null;
            }
            $out .= chr(($h1 << 4) | $h2);
        }

        return $out;
    }

    /**
     * Base64 按 Go 标准库解码：padded 为 true 时是带填充的标准编码（`=` 只能出现在结尾且个数正确），否则是不带填充的
     * 编码（不能有 `=`）；最后一组只有 1 个字符时失败。失败返回 null。
     */
    private static function base64Decode(string $text, bool $padded): ?string
    {
        if (preg_match('/^([A-Za-z0-9+\/]*)(=*)$/', $text, $matches) !== 1) {
            return null;
        }
        $data = $matches[1];
        $pads = strlen($matches[2]);
        $rest = strlen($data) % 4;
        $valid = $padded
            ? ($pads === 0 && $rest === 0) || ($pads === 2 && $rest === 2) || ($pads === 1 && $rest === 3)
            : $pads === 0 && $rest !== 1;
        if (!$valid) {
            return null;
        }
        $decoded = base64_decode($data, false);

        return $decoded === false ? null : $decoded;
    }

    /**
     * java.util.Base64 基本解码器能否解码（字符已由正则限定为 Base64 字母表加结尾的 `=`）：没有填充时最后一组不能只有
     * 1 个字符；有填充时只能是 2 个字符加 `==` 或 3 个字符加 `=`。
     */
    private static function javaBase64Valid(string $text): bool
    {
        $data = rtrim($text, '=');
        $pads = strlen($text) - strlen($data);

        return match (strlen($data) % 4) {
            0 => $pads === 0,
            1 => false,
            2 => $pads === 0 || $pads === 2,
            default => $pads === 0 || $pads === 1,
        };
    }

    /**
     * Charset#checkName：首字符必须是字母或数字（编码字的正则已限定其余字符）。
     */
    private static function javaCharsetName(string $name): bool
    {
        return ctype_alnum($name[0]);
    }

    /**
     * Long#parseLong（Go strconv.ParseInt(value, 10, 64)）：可带一个正负号，之后是十进制数字，不超出 long。
     */
    private static function javaLongValid(string $value): bool
    {
        if (preg_match('/^([+-]?)0*([0-9]+)$/', $value, $matches) !== 1) {
            return false;
        }
        $digits = ltrim($matches[2], '0');
        $limit = $matches[1] === '-' ? '9223372036854775808' : '9223372036854775807';

        return strlen($digits) < 19 || (strlen($digits) === 19 && strcmp($digits, $limit) <= 0);
    }

    /**
     * Integer#parseInt(两个字符, 16)：可带一个正负号（`-1` 为 -1），失败返回 null。
     */
    private static function javaHexByte(string $text): ?int
    {
        if (preg_match('/^([+-]?)([0-9A-Fa-f]+)$/', $text, $matches) !== 1) {
            return null;
        }
        $value = (int) hexdec($matches[2]);

        return $matches[1] === '-' ? -$value : $value;
    }

    private static function rfc5987AttrChar(string $byte): bool
    {
        return ctype_alnum($byte) || str_contains('!#$&+-.^_`|~', $byte);
    }

    private static function isMimeSpace(string $char): bool
    {
        return $char === ' ' || $char === "\t" || $char === "\r" || $char === "\n";
    }

    private static function hexValue(string $char): int
    {
        return ctype_xdigit($char) ? (int) hexdec($char) : -1;
    }

    /**
     * Tomcat 解析 RFC 2231 时的十六进制位（按 `码元 & 0x7F` 判断），不是十六进制时为 0。
     */
    private static function hexNibble(int $unit): int
    {
        $char = chr($unit & 0x7F);

        return ctype_xdigit($char) ? (int) hexdec($char) : 0;
    }

    /**
     * Java Character#isWhitespace：Unicode 空白（不含不换行空格 U+00A0、U+2007、U+202F）与 U+001C–U+001F。
     */
    private static function javaWhitespace(string $char): bool
    {
        if ($char === "\u{00A0}" || $char === "\u{2007}" || $char === "\u{202F}") {
            return false;
        }
        if (strlen($char) === 1) {
            return str_contains("\t\n\x0B\f\r\x1C\x1D\x1E\x1F ", $char);
        }

        return preg_match('/^[\p{Zs}\p{Zl}\p{Zp}]$/u', $char) === 1;
    }

    /**
     * @return list<int>
     */
    private static function utf16Units(string $text): array
    {
        if ($text === '') {
            return [];
        }
        $units = unpack('n*', mb_convert_encoding($text, 'UTF-16BE', 'UTF-8'));

        return $units === false ? [] : array_values(array_map('intval', $units));
    }
}
