<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\apilog\StringUtils;

/**
 * Java `framework.common.util.http.HttpUtils` 里文件 URL 用到的路径编码、解码与去查询串。
 */
final class HttpUtils
{
    /**
     * rawurlencode 之后还原的字符：Spring UriUtils#encodePathSegment 在路径段里原样保留的 sub-delims、`:`、`@`
     * （RFC 3986 pchar；字母数字与 `-._~` 本来就不编码）。
     */
    private const array PATH_SEGMENT_KEEP = [
        '%21' => '!', '%24' => '$', '%26' => '&', '%27' => "'", '%28' => '(', '%29' => ')', '%2A' => '*',
        '%2B' => '+', '%2C' => ',', '%3B' => ';', '%3D' => '=', '%3A' => ':', '%40' => '@',
    ];

    /**
     * HttpUtils#encodeUrlPath：按 `/` 切段（保留空段），逐段按 UriUtils#encodePathSegment（UTF-8）编码后再用 `/` 拼回；
     * 空串原样返回。
     */
    public static function encodeUrlPath(string $path): string
    {
        if ($path === '') {
            return $path;
        }

        return implode('/', array_map(self::encodePathSegment(...), explode('/', $path)));
    }

    /**
     * UriUtils#encodePathSegment（UTF-8）：路径段允许的字符原样保留，其余按 UTF-8 字节写成大写的 %XX。Java 的字符串
     * 没有非法 UTF-8，这里先把非法字节换成 U+FFFD。
     */
    public static function encodePathSegment(string $segment): string
    {
        return strtr(rawurlencode(StringUtils::scrub($segment)), self::PATH_SEGMENT_KEEP);
    }

    /**
     * HttpUtils#decodeUrlPath：`+` 保持字面（Java 先换成 %2B），其余按 java.net.URLDecoder（UTF-8）解码。`%` 之后不足
     * 两个字符或不是十六进制时抛 \InvalidArgumentException（Java IllegalArgumentException，按系统异常）；连续的 %XX
     * 合成字节后按 Java UTF-8 解码器解码（非法序列换成 U+FFFD）。
     */
    public static function decodeUrlPath(string $path): string
    {
        $out = '';
        $length = strlen($path);
        for ($i = 0; $i < $length;) {
            if ($path[$i] !== '%') {
                $out .= $path[$i];
                $i++;
                continue;
            }
            $bytes = '';
            while ($i + 2 < $length && $path[$i] === '%') {
                if (!ctype_xdigit($path[$i + 1]) || !ctype_xdigit($path[$i + 2])) {
                    throw new \InvalidArgumentException('URLDecoder: Illegal hex characters in escape (%) pattern');
                }
                $bytes .= chr((int) hexdec(substr($path, $i + 1, 2)));
                $i += 3;
            }
            if ($i < $length && $path[$i] === '%') {
                throw new \InvalidArgumentException('URLDecoder: Incomplete trailing escape (%) pattern');
            }
            $out .= Charsets::decodeUtf8($bytes);
        }

        return $out;
    }

    /**
     * HttpUtils#removeUrlPathQueryAndFragment：截掉第一个 `?` 或 `#`（取较前者）及之后的部分，不解析、不重新编码。
     */
    public static function removeUrlPathQueryAndFragment(string $path): string
    {
        $end = strcspn($path, '?#');

        return substr($path, 0, $end);
    }

    /**
     * HttpUtils#removeUrlQuery：不含 `?` 时原样返回；否则按 hutool UrlBuilder 重新拼出 `协议://主机[:端口]路径`：协议转小写，
     * 用户信息、查询串与片段去掉，路径逐段先解码（`+` 保持字面）再按路径段编码。没有协议的相对地址 Java 退回
     * `new File(url).toURI()`（拼上进程的工作目录），这里同样拼工作目录后按 file 协议输出。
     *
     * 地址的语法按 Go url.Parse 检查（同 Go，php/AGENTS.md 第 13 节）：控制字符、协议位置的 `:`、主机里不允许的字符、
     * 不合法的端口与 `%` 转义、缺 `]` 的 IPv6 地址等按系统异常「文件 URL 无法解析」，消息不带原地址（前端直传后登记的
     * 地址可能带预签名查询串，系统异常会写进应用日志与 API 错误日志）。路径按原文逐段处理（Go 先整体解码再取转义形式，
     * 两者只在同一路径里既有 `%2F` 又有需要转义的字符时不同，这里与 Java 先切段再解码一致）。
     */
    public static function removeUrlQuery(string $url): string
    {
        if (!str_contains($url, '?')) {
            return $url;
        }
        $trimmed = self::goTrimSpace($url);
        $hash = strpos($trimmed, '#');
        $rest = $hash === false ? $trimmed : substr($trimmed, 0, $hash);
        if (($hash !== false && !self::validEscapes(substr($trimmed, $hash + 1))) || preg_match('/[\x00-\x1F\x7F]/', $rest) === 1) {
            throw self::unparsable();
        }
        $scheme = '';
        if (preg_match('/^([A-Za-z][A-Za-z0-9+.\-]*):/', $rest, $matches) === 1) {
            $scheme = strtolower($matches[1]);
            $rest = substr($rest, strlen($matches[0]));
        } elseif (str_starts_with($rest, ':')) {
            throw self::unparsable();
        }
        if (str_ends_with($rest, '?') && substr_count($rest, '?') === 1) {
            $rest = substr($rest, 0, -1);
        } else {
            $rest = explode('?', $rest, 2)[0];
        }
        $opaque = null;
        if (!str_starts_with($rest, '/')) {
            if ($scheme !== '') {
                $opaque = $rest;
            } elseif (str_contains(explode('/', $rest, 2)[0], ':')) {
                throw self::unparsable();
            }
        }
        $host = '';
        if ($opaque === null && ($scheme !== '' || !str_starts_with($rest, '///')) && str_starts_with($rest, '//')) {
            $slash = strpos($rest, '/', 2);
            $host = self::parseAuthority($slash === false ? substr($rest, 2) : substr($rest, 2, $slash - 2));
            $rest = $slash === false ? '' : substr($rest, $slash);
        }
        if ($opaque === null && !self::validEscapes($rest)) {
            throw self::unparsable();
        }
        if ($scheme === '') {
            $directory = getcwd();
            if ($directory === false) {
                throw new \RuntimeException('无法取得工作目录');
            }

            return 'file:' . self::rebuildPath(self::cleanPath($directory . '/' . $url));
        }
        $out = $scheme . ':';
        if ($host !== '' || $opaque === null) {
            $out .= '//' . $host;
        }

        return $out . self::rebuildPath($opaque === null ? $rest : '/' . $opaque);
    }

    /**
     * hutool UrlPath：按 `/` 切段（保留空段与结尾的 `/`），每段解码后按路径段编码。解码失败或结果不是合法 UTF-8 的段
     * 原样保留。
     */
    public static function rebuildPath(string $path): string
    {
        $segments = explode('/', $path);
        foreach ($segments as $index => $segment) {
            try {
                $decoded = self::decodeUrlPath($segment);
            } catch (\InvalidArgumentException) {
                continue;
            }
            if (mb_check_encoding($decoded, 'UTF-8')) {
                $segments[$index] = self::encodePathSegment($decoded);
            }
        }

        return implode('/', $segments);
    }

    private static function unparsable(): \RuntimeException
    {
        return new \RuntimeException('文件 URL 无法解析');
    }

    /**
     * 用户信息与主机（Go parseAuthority）：返回解码后的主机（含端口），用户信息只做校验。
     */
    private static function parseAuthority(string $authority): string
    {
        $at = strrpos($authority, '@');
        if ($at === false) {
            return self::parseHost($authority);
        }
        $userinfo = substr($authority, 0, $at);
        if (preg_match('/^[A-Za-z0-9\-._:~!$&\'()*+,;=%@]*$/', $userinfo) !== 1 || !self::validEscapes($userinfo)) {
            throw self::unparsable();
        }

        return self::parseHost(substr($authority, $at + 1));
    }

    /**
     * Go parseHost：`[IPv6]` 须有 `]`，端口只能是数字；主机里只允许字母数字、`-._~`、子分隔符、`:[]<>"` 与非 ASCII 字节，
     * `%` 转义须完整且不能编码 ASCII（`%25` 除外）。返回解码后的主机。
     */
    private static function parseHost(string $host): string
    {
        if (str_starts_with($host, '[')) {
            $close = strrpos($host, ']');
            if ($close === false || !self::validOptionalPort(substr($host, $close + 1))) {
                throw self::unparsable();
            }
        } else {
            $colon = strrpos($host, ':');
            if ($colon !== false && !self::validOptionalPort(substr($host, $colon))) {
                throw self::unparsable();
            }
        }
        $out = '';
        $length = strlen($host);
        for ($i = 0; $i < $length;) {
            $char = $host[$i];
            if ($char === '%') {
                if ($i + 2 >= $length || !ctype_xdigit($host[$i + 1]) || !ctype_xdigit($host[$i + 2])
                    || (hexdec($host[$i + 1]) < 8 && substr($host, $i, 3) !== '%25')) {
                    throw self::unparsable();
                }
                $out .= chr((int) hexdec(substr($host, $i + 1, 2)));
                $i += 3;
                continue;
            }
            if (ord($char) < 0x80 && !ctype_alnum($char) && !str_contains("!$&'()*+,;=:[]<>\"-_.~", $char)) {
                throw self::unparsable();
            }
            $out .= $char;
            $i++;
        }

        return $out;
    }

    private static function validOptionalPort(string $port): bool
    {
        return $port === '' || preg_match('/^:[0-9]*$/', $port) === 1;
    }

    /**
     * 每个 `%` 之后都是两个十六进制字符。
     */
    private static function validEscapes(string $text): bool
    {
        return preg_match('/%(?![0-9A-Fa-f]{2})/', $text) !== 1;
    }

    /**
     * Go strings.TrimSpace：去掉首尾的 Unicode 空白。
     */
    private static function goTrimSpace(string $text): string
    {
        $space = '[\t\n\x0B\f\r \x{85}\x{A0}\x{1680}\x{2000}-\x{200A}\x{2028}\x{2029}\x{202F}\x{205F}\x{3000}]';

        return preg_replace('/^' . $space . '+|' . $space . '+$/u', '', $text) ?? trim($text, "\t\n\x0B\f\r ");
    }

    /**
     * Go filepath.Clean（绝对路径）：合并重复的 `/`，去掉 `.`，按字面处理 `..`，去掉结尾的 `/`。
     */
    private static function cleanPath(string $path): string
    {
        $parts = [];
        foreach (explode('/', $path) as $part) {
            if ($part === '' || $part === '.') {
                continue;
            }
            if ($part === '..') {
                array_pop($parts);
                continue;
            }
            $parts[] = $part;
        }

        return '/' . implode('/', $parts);
    }
}
