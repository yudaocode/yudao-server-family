<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\common\exception\ServiceException;
use think\Validate;

/**
 * 用 ThinkValidate 执行 Java Bean Validation 约束：每条约束是返回 true 或错误文案的闭包，文案取自 Java VO 的注解。
 *
 * 失败时 msg 是「请求参数不正确:」加首个违规的文案：按字段声明顺序、字段内按约束声明顺序取第一个（Java 不保证这个
 * 顺序，记在「与 Java 的差异」，共用 E2E 只断言单字段失败）。闭包在空值时也会执行，null 是否合法由各约束自己决定
 * （与 Hibernate Validator 一样，除 NotNull、NotEmpty、NotBlank 外 null 都合法）。
 */
final class Validation
{
    /** DomainNameUtil.IP_V6_DOMAIN。 */
    private const string IPV6 = '(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}|(?:[0-9a-f]{1,4}:){1,7}:|(?:[0-9a-f]{1,4}:){1,6}:[0-9a-f]{1,4}'
        . '|(?:[0-9a-f]{1,4}:){1,5}(?::[0-9a-f]{1,4}){1,2}|(?:[0-9a-f]{1,4}:){1,4}(?::[0-9a-f]{1,4}){1,3}'
        . '|(?:[0-9a-f]{1,4}:){1,3}(?::[0-9a-f]{1,4}){1,4}|(?:[0-9a-f]{1,4}:){1,2}(?::[0-9a-f]{1,4}){1,5}'
        . '|[0-9a-f]{1,4}:(?::[0-9a-f]{1,4}){1,6}|:(?:(?::[0-9a-f]{1,4}){1,7}|:)|fe80:(?::[0-9a-f]{0,4}){0,4}%[0-9a-z]+'
        . '|::(?:ffff(?::0{1,4})?:)?' . self::IPV4_OCTETS . '|(?:[0-9a-f]{1,4}:){1,4}:' . self::IPV4_OCTETS . ')';

    private const string IPV4_OCTETS = '(?:(?:25[0-5]|(?:2[0-4]|1?[0-9])?[0-9])\.){3}(?:25[0-5]|(?:2[0-4]|1?[0-9])?[0-9])';

    /**
     * @param array<string, mixed> $data
     * @param array<string, list<\Closure>> $rules 字段名 → 约束
     */
    public static function check(array $data, array $rules): void
    {
        $validate = new Validate();
        $validate->rule($rules);
        if (!$validate->check($data)) {
            $error = $validate->getError();
            if (is_array($error)) {
                $error = (string) reset($error);
            }

            throw ServiceException::invalidParam((string) $error);
        }
    }

    /** @NotNull */
    public static function notNull(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => $value !== null ? true : $message;
    }

    /** @NotEmpty（字符串）：null 与空串违规。 */
    public static function notEmpty(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value !== null && $value !== '') ? true : $message;
    }

    /** @NotBlank：null 与 String#trim 后为空违规，即只含 U+0020 及以下的字符；全角空格、U+00A0 不算空白。 */
    public static function notBlank(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value !== null
            && trim((string) $value, "\x00..\x20") !== '') ? true : $message;
    }

    /** @Length / @Size（字符串）：按 Java String#length 的 UTF-16 码元计数，null 合法。 */
    public static function length(int $min, int $max, string $message): \Closure
    {
        return static function (mixed $value) use ($min, $max, $message): bool|string {
            if ($value === null) {
                return true;
            }
            $length = self::utf16Length((string) $value);

            return ($length >= $min && $length <= $max) ? true : $message;
        };
    }

    /** @Pattern：整串匹配（Matcher#matches），null 合法。正则用 `\z` 结尾，PHP 的 `$` 会放过结尾的换行。 */
    public static function pattern(string $regex, string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value === null
            || preg_match($regex, (string) $value) === 1) ? true : $message;
    }

    /**
     * @InEnum：取值必须在列表里，null 合法。
     *
     * @param list<int|string> $values
     */
    public static function in(array $values, string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value === null || in_array($value, $values, true)) ? true : $message;
    }

    /**
     * @AssertTrue：按整个请求对象判断。
     *
     * @param \Closure(array<string, mixed>): bool $predicate
     */
    public static function assertTrue(\Closure $predicate, string $message): \Closure
    {
        return static fn(mixed $value, array $data): bool|string => $predicate($data) ? true : $message;
    }

    /**
     * Hibernate Validator 8 @Email：null 与空串合法；按最后一个 @ 拆成本地部分（不超过 64）与域名（不超过 255，单段不超过
     * 63），正则取自 AbstractEmailValidator / DomainNameUtil（不区分大小写）。域名也可以是 `[IPv4]`、`[IPv6:…]`。
     * Java 还用 IDN.toASCII 拒绝含未分配字符、从右到左文字与其它字符混排、转码后超长的国际化域名，这里没有实现。
     */
    public static function email(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value === null || $value === '' || self::isEmail((string) $value))
            ? true : $message;
    }

    /**
     * Hibernate Validator @URL（未指定 protocol、host、port）：null 与空串合法，否则须能按 java.net.URL 解析（UrlSpec）。
     */
    public static function url(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value === null || $value === '' || UrlSpec::isValid((string) $value))
            ? true : $message;
    }

    /**
     * yudao @Mobile：null 与空串合法，否则匹配 ValidationUtils.PATTERN_MOBILE。
     */
    public static function mobile(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value === null || $value === ''
            || preg_match('/^(?:(?:\+|00)86)?1(?:(?:3[\d])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[\d])|(?:9[0-3,5-9]))\d{8}\z/', (string) $value) === 1)
            ? true : $message;
    }

    public static function isEmail(string $value): bool
    {
        $at = strrpos($value, '@');
        if ($at === false) {
            return false;
        }
        $local = substr($value, 0, $at);
        $domain = substr($value, $at + 1);
        $atom = "a-z0-9!#$%&'*+\\/=?^_`{|}~\\x{0080}-\\x{FFFF}\\-";
        $quoted = '"(?:[a-z0-9!#$%&\'*.(),<>\[\]:;  @+\/=?^_`{|}~\x{0080}-\x{FFFF}\-]|\\\\\\\\|\\\\")+"';
        $localPattern = '/^(?:[' . $atom . ']+|' . $quoted . ')(?:\.(?:[' . $atom . ']+|' . $quoted . '))*\z/iu';
        if (self::utf16Length($local) > 64 || preg_match($localPattern, $local) !== 1) {
            return false;
        }
        if ($domain === '' || str_ends_with($domain, '.') || self::utf16Length($domain) > 255) {
            return false;
        }
        foreach (explode('.', $domain) as $label) {
            if (self::utf16Length($label) > 63) {
                return false;
            }
        }
        $char = "a-z\\x{0080}-\\x{FFFF}0-9!#$%&'*+\\/=?^_`{|}~";
        $domainPattern = '/^(?:[' . $char . ']-*)*[' . $char . ']+(?:\.(?:[' . $char . ']-*)*[' . $char . ']+)*\z'
            . '|^\[(?:[0-9]{1,3}(?:\.[0-9]{1,3}){3}|IPv6:' . self::IPV6 . ')\]\z/iu';

        return preg_match($domainPattern, $domain) === 1;
    }

    public static function utf16Length(string $value): int
    {
        if (mb_check_encoding($value, 'UTF-8')) {
            // 合法 UTF-8：字符数加上四字节字符（各占两个码元）的个数，不把长文本拆成数组
            return mb_strlen($value, 'UTF-8') + (int) preg_match_all('/[\xF0-\xF4]/', $value);
        }
        $length = 0;
        foreach (mb_str_split($value, 1, 'UTF-8') as $char) {
            $length += mb_ord($char, 'UTF-8') > 0xFFFF ? 2 : 1;
        }

        return $length;
    }

    /**
     * Hutool StrUtil.isBlank：每个字符都是 CharUtil.isBlankChar（Character.isWhitespace、Character.isSpaceChar、U+FEFF、
     * U+202A、U+0000、U+3164、U+2800、U+200C、U+180E）；空串为 true。不是合法 UTF-8 时按非空白。
     */
    public static function isHutoolBlank(string $value): bool
    {
        return preg_match('/[^\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Z}\x{FEFF}\x{202A}\x{0000}\x{3164}\x{2800}\x{200C}\x{180E}]/u', $value) === 0;
    }
}
