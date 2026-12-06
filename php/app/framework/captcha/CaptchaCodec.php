<?php

declare(strict_types=1);

namespace app\framework\captcha;

/**
 * AJ-Captcha 的密钥、AES 加解密与坐标解析（AESUtil、PointVO#parse、JsonUtil#parseArray）。
 */
final class CaptchaCodec
{
    private const string KEY_CHARS = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';

    /**
     * AESUtil.getKey()：16 个字母数字字符。
     */
    public static function generateKey(): string
    {
        $key = '';
        for ($i = 0; $i < 16; ++$i) {
            $key .= self::KEY_CHARS[random_int(0, strlen(self::KEY_CHARS) - 1)];
        }

        return $key;
    }

    /**
     * 挑战 token：随机 32 位小写十六进制。
     */
    public static function newToken(): string
    {
        return bin2hex(random_bytes(16));
    }

    public static function isGeneratedToken(string $token): bool
    {
        return preg_match('/^[0-9a-f]{32}\z/', $token) === 1;
    }

    /**
     * AES/ECB/PKCS5Padding 后标准 Base64；key 为空白时原样返回。
     */
    public static function encrypt(string $plain, string $key): string
    {
        if (trim($key) === '') {
            return $plain;
        }
        if (strlen($key) !== 16) {
            throw new CaptchaFailure('0001', 'Invalid AES key length: ' . strlen($key) . ' bytes');
        }
        $encrypted = openssl_encrypt($plain, 'aes-128-ecb', $key, OPENSSL_RAW_DATA);
        if ($encrypted === false) {
            throw new CaptchaFailure('0001', 'AES 加密失败');
        }

        return base64_encode($encrypted);
    }

    /**
     * 解密；key 为空白时原样返回；密文为空时为 null（Java 返回 null）。失败按 AJ 抛出的异常文案返回 0001。
     */
    public static function decrypt(string $encrypted, string $key): ?string
    {
        if (trim($key) === '') {
            return $encrypted;
        }
        if ($encrypted === '') {
            return null;
        }
        $data = base64_decode($encrypted, true);
        if ($data === false) {
            throw new CaptchaFailure('0001', 'Illegal base64 character');
        }
        if ($data === '' || strlen($data) % 16 !== 0) {
            throw new CaptchaFailure('0001', 'Input length must be multiple of 16 when decrypting with padded cipher');
        }
        $plain = openssl_decrypt($data, 'aes-128-ecb', $key, OPENSSL_RAW_DATA);
        if ($plain === false) {
            throw new CaptchaFailure('0001', 'Given final block not properly padded. Such issues can arise if a bad key is used during decryption.');
        }

        return mb_scrub($plain, 'UTF-8');
    }

    /**
     * PointVO#toJsonString：{"secretKey":"%s","x":%d,"y":%d}。
     */
    public static function pointJson(string $secretKey, int $x, int $y): string
    {
        return sprintf('{"secretKey":"%s","x":%d,"y":%d}', $secretKey, $x, $y);
    }

    /**
     * PointVO#parse：手写的宽松解析，格式不对时为 null（Java JsonUtil.parseObject 捕获异常后返回 null）。
     *
     * @return array{secretKey: string, x: int, y: int}|null
     */
    public static function parsePoint(string $text): ?array
    {
        $text = self::replaceFirst($text, ',{', '{');
        $text = self::replaceFirst($text, '{', '');
        $text = self::replaceFirst($text, '}', '');
        $text = str_replace('"', '', $text);
        $point = ['secretKey' => '', 'x' => 0, 'y' => 0];
        foreach (self::javaSplit($text, ',') as $item) {
            $parts = self::javaSplit($item, ':');
            if (count($parts) < 2) {
                return null;
            }
            $value = $parts[1];
            switch ($parts[0]) {
                case 'x':
                case 'y':
                    $number = self::javaDoubleInt($value);
                    if ($number === null) {
                        return null;
                    }
                    $point[$parts[0]] = $number;
                    break;
                case 'secretKey':
                    $point['secretKey'] = $value;
                    break;
            }
        }

        return $point;
    }

    /**
     * JsonUtil#parseArray：去掉第一个 [ 与 ]，按 } 拆分逐个解析；解析失败的元素为 null。
     *
     * @return list<array{secretKey: string, x: int, y: int}|null>
     */
    public static function parsePoints(string $text): array
    {
        $text = self::replaceFirst($text, '[', '');
        $text = self::replaceFirst($text, ']', '');
        $result = [];
        foreach (self::javaSplit($text, '}') as $item) {
            $result[] = self::parsePoint($item);
        }

        return $result;
    }

    /**
     * Java Double.valueOf(s).intValue()：去掉首尾空白，向零截断，越界饱和，NaN 为 0；不是数字时为 null。
     */
    public static function javaDoubleInt(string $value): ?int
    {
        $text = trim($value, "\x00..\x20");
        if ($text !== '' && str_contains('dDfF', $text[strlen($text) - 1])) {
            $text = substr($text, 0, -1);
        }
        $number = match ($text) {
            'NaN', '+NaN', '-NaN' => NAN,
            'Infinity', '+Infinity' => INF,
            '-Infinity' => -INF,
            default => null,
        };
        if ($number === null) {
            if (preg_match('/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\z/', $text) !== 1) {
                return null;
            }
            $number = (float) $text;
        }

        return match (true) {
            is_nan($number) => 0,
            $number >= 2147483647 => 2147483647,
            $number <= -2147483648 => -2147483648,
            default => (int) $number,
        };
    }

    /**
     * Java String#split（字面分隔符）：去掉末尾的空串。
     *
     * @param non-empty-string $separator
     * @return list<string>
     */
    public static function javaSplit(string $text, string $separator): array
    {
        $parts = explode($separator, $text);
        while (count($parts) > 1 && $parts[count($parts) - 1] === '') {
            array_pop($parts);
        }
        if (count($parts) === 1 && $parts[0] === '' && $text !== '') {
            return [];
        }

        return $parts;
    }

    private static function replaceFirst(string $text, string $search, string $replace): string
    {
        $index = strpos($text, $search);

        return $index === false ? $text : substr_replace($text, $replace, $index, strlen($search));
    }
}
