<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * java.net.URI（JDK 17，RFC 2396 + RFC 2732 变体）的解析，只保留 Tika 用到的结果：
 * MimeTypes.detect 会先 `new URI(resourceName)`，成功时取 scheme 与解码后的 path 的最后一段作为文件名，
 * 失败（URISyntaxException）时直接用原字符串。因此「含空格、反斜杠、%、# 的名字」的行为与普通路径不同。
 * 输入按 UTF-16 码元处理。
 */
final class UriUtils
{
    private const string MARK = "-_.!~*'()";

    private const string RESERVED = ';/?:@&=+$,[]';

    private const string DASH_DOT = '-.';

    private const string PCHAR = ':@&=+$,';

    private const string USER_INFO = ';:&=+$,';

    private const string REG_NAME = '$,;:@&=+';

    private const string SERVER_ONLY = ':@[]';

    /** URIC：reserved + unreserved + escaped */
    private const string SET_URIC = self::RESERVED . self::MARK;

    private const string SET_PATH = self::PCHAR . self::MARK . ';/';

    private const string SET_REG_NAME = self::REG_NAME . self::MARK;

    private const string SET_SERVER = self::USER_INFO . self::MARK . self::DASH_DOT . self::SERVER_ONLY;

    /** 带 `]` 的 IPv6 字面量允许 `%` 作为 scope id 的分隔符 */
    private const string SET_SERVER_PERCENT = self::SET_SERVER . '%';

    private const string SCHEME_EXTRA = '+-.';

    /** @param list<int> $in */
    private function __construct(private readonly array $in) {}

    /**
     * 对应 `new URI(s)`，成功返回解析结果；URISyntaxException 的情形返回 null。
     */
    public static function parse(string $s): ?UriResult
    {
        return (new self(StringUtils::utf16Units($s)))->run();
    }

    private static function isAlphaNum(int $c): bool
    {
        return ($c >= 0x30 && $c <= 0x39) || ($c >= 0x61 && $c <= 0x7A) || ($c >= 0x41 && $c <= 0x5A);
    }

    private static function isHex(int $c): bool
    {
        return ($c >= 0x30 && $c <= 0x39) || ($c >= 0x61 && $c <= 0x66) || ($c >= 0x41 && $c <= 0x46);
    }

    private static function inSet(string $chars, int $c): bool
    {
        return $c < 128 && (self::isAlphaNum($c) || strpos($chars, chr($c)) !== false);
    }

    private function at(int $start, int $end, int $c): bool
    {
        return $start < $end && $this->in[$start] === $c;
    }

    /**
     * Parser.scanEscape：返回 [转义序列结束位置, 是否合法]；`%` 后不是两位十六进制时 URI 非法。
     *
     * @return array{0: int, 1: bool}
     */
    private function scanEscape(int $start, int $n, int $first): array
    {
        if ($first === 0x25) {
            if ($start + 3 <= $n && self::isHex($this->in[$start + 1]) && self::isHex($this->in[$start + 2])) {
                return [$start + 3, true];
            }

            return [$start, false];
        }
        if ($first > 128 && !StringUtils::isSpaceChar($first) && !self::isIsoControl($first)) {
            return [$start + 1, true];
        }

        return [$start, true];
    }

    private static function isIsoControl(int $c): bool
    {
        return $c <= 0x1F || ($c >= 0x7F && $c <= 0x9F);
    }

    /**
     * Parser.scan(start, n, lowMask, highMask)：返回第一个不属于字符集的位置。
     * 遇到非法转义（`%` 后没有两位十六进制）时返回 ok=false。
     *
     * @return array{0: int, 1: bool}
     */
    private function scanSet(int $start, int $n, string $chars): array
    {
        $i = $start;
        while ($i < $n) {
            $c = $this->in[$i];
            if (self::inSet($chars, $c)) {
                $i++;

                continue;
            }
            [$q, $ok] = $this->scanEscape($i, $n, $c);
            if (!$ok) {
                return [$i, false];
            }
            if ($q > $i) {
                $i = $q;

                continue;
            }
            break;
        }

        return [$i, true];
    }

    /**
     * Parser.checkChars：区间内全部字符属于字符集。
     */
    private function checkChars(int $start, int $end, string $chars): bool
    {
        [$q, $ok] = $this->scanSet($start, $end, $chars);

        return $ok && $q >= $end;
    }

    /**
     * Parser.scan(start, end, stop)：扫到 $stop 中任一字符或结尾。
     */
    private function scanStop(int $start, int $end, string $stop): int
    {
        $i = $start;
        while ($i < $end) {
            $c = $this->in[$i];
            if ($c < 128 && strpos($stop, chr($c)) !== false) {
                break;
            }
            $i++;
        }

        return $i;
    }

    private function run(): ?UriResult
    {
        $n = count($this->in);
        $scheme = null;
        $path = null;

        // scan(0, n, "/?#", ":")：先遇到 / ? # 返回 -1，遇到 : 停下
        $colon = 0;
        while ($colon < $n) {
            $c = $this->in[$colon];
            if ($c === 0x2F || $c === 0x3F || $c === 0x23) {
                $colon = -1;
                break;
            }
            if ($c === 0x3A) {
                break;
            }
            $colon++;
        }
        if ($colon >= 0 && $this->at($colon, $n, 0x3A)) {
            if ($colon === 0) {
                return null;
            }
            $first = $this->in[0];
            if (!(($first >= 0x61 && $first <= 0x7A) || ($first >= 0x41 && $first <= 0x5A))) {
                return null;
            }
            for ($k = 1; $k < $colon; $k++) {
                $c = $this->in[$k];
                if (!self::isAlphaNum($c) && !($c < 128 && strpos(self::SCHEME_EXTRA, chr($c)) !== false)) {
                    return null;
                }
            }
            $scheme = StringUtils::fromUtf16Units(array_slice($this->in, 0, $colon));
            $pos = $colon + 1;
            if ($this->at($pos, $n, 0x2F)) {
                $pos = $this->parseHierarchical($pos, $n, $path);
                if ($pos < 0) {
                    return null;
                }
            } else {
                // 不透明 URI：scheme-specific part 必须非空，且没有 path
                $q = $this->scanStop($pos, $n, '#');
                if ($q <= $pos || !$this->checkChars($pos, $q, self::SET_URIC)) {
                    return null;
                }
                $pos = $q;
            }
        } else {
            $pos = $this->parseHierarchical(0, $n, $path);
            if ($pos < 0) {
                return null;
            }
        }
        if ($this->at($pos, $n, 0x23)) {
            if (!$this->checkChars($pos + 1, $n, self::SET_URIC)) {
                return null;
            }
            $pos = $n;
        }
        if ($pos < $n) {
            return null;
        }

        return new UriResult($scheme, $path);
    }

    /**
     * Parser.parseHierarchical：`[//authority]path[?query]`。成功返回新位置并设置 $path，失败返回 -1。
     */
    private function parseHierarchical(int $start, int $n, ?string &$path): int
    {
        $pos = $start;
        if ($this->at($pos, $n, 0x2F) && $this->at($pos + 1, $n, 0x2F)) {
            $pos += 2;
            $q = $this->scanStop($pos, $n, '/?#');
            if ($q > $pos) {
                if (!$this->parseAuthority($pos, $q)) {
                    return -1;
                }
                $pos = $q;
            } elseif ($q >= $n) {
                return -1;
            }
            // 允许空 authority 后跟非空 path、query 或 fragment
        }
        $q = $this->scanStop($pos, $n, '?#');
        if (!$this->checkChars($pos, $q, self::SET_PATH)) {
            return -1;
        }
        $path = self::decodePath(array_slice($this->in, $pos, $q - $pos));
        $pos = $q;
        if ($this->at($pos, $n, 0x3F)) {
            $pos++;
            $q = $this->scanStop($pos, $n, '#');
            if (!$this->checkChars($pos, $q, self::SET_URIC)) {
                return -1;
            }
            $pos = $q;
        }

        return $pos;
    }

    /**
     * Parser.parseAuthority：authority 既可以是 server 也可以是 registry 形式，
     * 只要字符合法且（含 `[` 时）IPv6 字面量正确即可。
     */
    private function parseAuthority(int $start, int $n): bool
    {
        $serverSet = self::SET_SERVER;
        for ($i = $start; $i < $n; $i++) {
            if ($this->in[$i] === 0x5D) {
                $serverSet = self::SET_SERVER_PERCENT;
                break;
            }
        }
        [$q, $ok] = $this->scanSet($start, $n, $serverSet);
        $serverChars = $ok && $q === $n;
        [$q, $ok] = $this->scanSet($start, $n, self::SET_REG_NAME);
        $regChars = $ok && $q === $n;
        if ($regChars) {
            return true;
        }
        if (!$serverChars) {
            return false;
        }

        return self::validBracketServer(StringUtils::fromUtf16Units(array_slice($this->in, $start, $n - $start)));
    }

    /**
     * 校验含 IPv6 字面量的 server 形式：`[userinfo@][ipv6][:port]`。
     */
    private static function validBracketServer(string $auth): bool
    {
        $at = strrpos($auth, '@');
        if ($at !== false) {
            $auth = substr($auth, $at + 1);
        }
        if (!str_starts_with($auth, '[')) {
            return false;
        }
        $end = strpos($auth, ']');
        if ($end === false || $end < 2) {
            return false;
        }
        $host = substr($auth, 1, $end - 1);
        $pct = strpos($host, '%');
        if ($pct !== false) {
            if ($pct + 1 === strlen($host)) {
                return false;
            }
            $host = substr($host, 0, $pct);
        }
        if (filter_var($host, FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) === false) {
            return false;
        }
        $rest = substr($auth, $end + 1);
        if ($rest === '') {
            return true;
        }
        if ($rest[0] !== ':') {
            return false;
        }

        return preg_match('/\A[0-9]*\z/', substr($rest, 1)) === 1;
    }

    /**
     * URI.decode：把 %XX 按 UTF-8 解码，非法序列换成 U+FFFD。
     *
     * @param list<int> $units
     */
    private static function decodePath(array $units): string
    {
        $s = StringUtils::fromUtf16Units($units);
        if (!str_contains($s, '%')) {
            return $s;
        }
        $b = '';
        $n = strlen($s);
        for ($i = 0; $i < $n;) {
            if ($s[$i] !== '%') {
                $b .= $s[$i];
                $i++;

                continue;
            }
            $raw = '';
            while ($i + 2 < $n && $s[$i] === '%') {
                $raw .= chr((self::hexValue($s[$i + 1]) << 4) | self::hexValue($s[$i + 2]));
                $i += 3;
            }
            $b .= StringUtils::scrub($raw);
        }

        return $b;
    }

    private static function hexValue(string $c): int
    {
        return (int) hexdec($c);
    }
}
