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
     * HttpUtils#removeUrlQuery：不含 `?` 时原样返回；否则照 hutool `UrlBuilder.of(url)` 去掉用户信息、查询串与片段，按
     * `协议://主机[:端口]路径` 重新拼出，协议转小写，路径逐段解码后再编码。java.net.URL 解析不了的（没有协议、协议不认识、
     * 主机或端口不合法）照 hutool 当作本地文件，按 `new File(url).toURI()` 输出，查询串留在路径里。`classpath:` 开头时
     * Java 找不到资源、抛空指针，这里同样按系统异常。
     */
    public static function removeUrlQuery(string $url): string
    {
        if (!str_contains($url, '?')) {
            return $url;
        }
        $url = self::trimBlank($url);
        if (str_starts_with($url, 'classpath:')) {
            throw new \RuntimeException('文件 URL 无法解析');
        }
        // java.net.URL rejects an HTTP(S) authority with an unclosed IPv6 bracket.
        // Do not fall back to a local file URI for this malformed remote URL.
        if (preg_match('/^https?:\/\/\\[[^\/?#\\]]*(?:[\/?#]|$)/i', $url) === 1) {
            throw new \RuntimeException('文件 URL 无法解析');
        }
        $parts = self::parseUrl($url);
        if ($parts === null) {
            return self::fileUri($url);
        }
        [$scheme, $authority, $path] = $parts;

        return $scheme . ':' . ($authority === '' ? '' : '//' . $authority) . self::rebuildPath($path);
    }

    /**
     * java.net.URL(String)：返回小写协议、`主机[:端口]`（没有主机时为空串）与未解码的路径，MalformedURLException 时返回
     * null。只认 http、https、ftp、file、mailto。
     *
     * @return array{0: string, 1: string, 2: string}|null
     */
    private static function parseUrl(string $url): ?array
    {
        $spec = trim($url, "\x00..\x20");
        if (strncasecmp($spec, 'url:', 4) === 0) {
            $spec = substr($spec, 4);
        }
        if (preg_match('/^(https?|ftp|file|mailto):/i', $spec, $matches) !== 1) {
            return null;
        }
        $scheme = strtolower($matches[1]);
        $rest = explode('#', substr($spec, strlen($matches[0])), 2)[0];
        if ($scheme === 'mailto') {
            // mailto 的处理器不解析主机，路径截到最后一个 `?`；内容为空时报错
            $query = strrpos($rest, '?');

            return trim($rest) === '' ? null : [$scheme, '', $query === false ? $rest : substr($rest, 0, $query)];
        }
        $rest = explode('?', $rest, 2)[0];
        $authority = '';
        // `////` 开头是 UNC 路径，没有主机
        if (str_starts_with($rest, '//') && !str_starts_with($rest, '////')) {
            $length = strcspn($rest, '/', 2);
            $authority = self::parseAuthority(substr($rest, 2, $length));
            if ($authority === null) {
                return null;
            }
            $rest = substr($rest, 2 + $length);
        }

        return [$scheme, $authority, $rest];
    }

    /**
     * URLStreamHandler#parseURL 的主机部分：去掉用户信息，返回 `主机[:端口]`，不合法时返回 null。有多个 `@` 时没有主机；
     * 端口按 Integer.parseInt 取值，为空或 -1 时不带端口。
     */
    private static function parseAuthority(string $authority): ?string
    {
        $parts = explode('@', $authority);
        if (count($parts) > 2) {
            return '';
        }
        $host = $parts[count($parts) - 1];
        $port = '';
        if (str_starts_with($host, '[')) {
            $close = strpos($host, ']');
            if ($close === false) {
                return null;
            }
            $port = substr($host, $close + 1);
            $host = substr($host, 0, $close + 1);
            $address = explode('%', substr($host, 1, -1), 2);
            if (($address[1] ?? null) === '' || filter_var($address[0], FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) === false) {
                return null;
            }
        } elseif (str_contains($host, ':')) {
            $port = strstr($host, ':');
            $host = substr($host, 0, -strlen($port));
        }
        // IPAddressUtil 拒绝的主机字符：控制字符，以及兼容分解后含 `/`、`?`、`#`、`:`、`@` 的字符
        if (preg_match('/[\x00-\x1F\x7F\x{2047}-\x{2049}\x{2100}\x{2101}\x{2105}\x{2106}\x{2A74}\x{FE55}\x{FE56}\x{FE5F}\x{FE6B}\x{FF03}\x{FF0F}\x{FF1A}\x{FF1F}\x{FF20}]/u', $host) !== 0) {
            return null;
        }
        if ($port === '' || $port === ':') {
            return $host;
        }
        if (preg_match('/^:([+-]?[0-9]+)$/D', $port, $matches) !== 1) {
            return null;
        }
        $number = (int) $matches[1];
        if ($number < -1 || $number > 0x7FFFFFFF) {
            return null;
        }

        return $number === -1 ? $host : $host . ':' . $number;
    }

    /**
     * hutool UrlPath：首尾各去掉一个 `/` 与空白，按 `/` 切段（保留空段），每段解码后按路径段编码；原路径以 `/` 结尾时
     * 保留结尾的 `/`。`%` 之后不是两个十六进制字符时，`%` 按字面处理。
     */
    private static function rebuildPath(string $path): string
    {
        $trimmed = self::trimBlank($path);
        $trimmed = str_starts_with($trimmed, '/') ? substr($trimmed, 1) : $trimmed;
        $trimmed = str_ends_with($trimmed, '/') ? substr($trimmed, 0, -1) : $trimmed;
        $trimmed = self::trimBlank($trimmed);
        $out = '';
        foreach ($trimmed === '' ? [] : explode('/', $trimmed) as $segment) {
            $bytes = preg_replace_callback('/%([0-9A-Fa-f]{2})/', static fn(array $match): string => chr((int) hexdec($match[1])), $segment);
            $out .= '/' . self::encodePathSegment(Charsets::decodeUtf8($bytes ?? $segment));
        }

        return str_ends_with($path, '/') && !str_ends_with($out, '/') ? $out . '/' : $out;
    }

    /**
     * `new File(path).toURI()`：相对路径拼进程的工作目录，合并重复的 `/`，去掉结尾的 `/`，`.` 与 `..` 保留。
     */
    private static function fileUri(string $path): string
    {
        if (!str_starts_with($path, '/')) {
            $directory = getcwd();
            if ($directory === false) {
                throw new \RuntimeException('无法取得工作目录');
            }
            $path = $directory . '/' . $path;
        }

        return 'file:' . self::encodeUrlPath(rtrim(preg_replace('#/{2,}#', '/', $path) ?? $path, '/'));
    }

    /**
     * hutool StrUtil.trim：去掉首尾的空白字符，字符范围同 Validation::isHutoolBlank。
     */
    private static function trimBlank(string $text): string
    {
        $blank = '[\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Z}\x{FEFF}\x{202A}\x{0000}\x{3164}\x{2800}\x{200C}\x{180E}]';

        return preg_replace('/\A' . $blank . '+|' . $blank . '+\z/u', '', $text) ?? $text;
    }
}
