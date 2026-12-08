<?php

declare(strict_types=1);

namespace app\framework\db;

/**
 * 字段加密（Java EncryptTypeHandler：hutool 5.8.48 SecureUtil.aes(密钥字节)，即 AES/ECB/PKCS5Padding；同 Go
 * `db.Encryptor`）。写入为标准 Base64；读取按 hutool SecureUtil.decode 先认十六进制、否则按 hutool 的宽松 Base64 解码。
 */
final readonly class Encryptor
{
    /** Java application.yaml 的 mybatis-plus.encryptor.password。 */
    public const string DEFAULT_PASSWORD = 'XDV71a+xqStEA3WH';

    private string $cipher;

    /**
     * 用密钥的 UTF-8 字节作 AES 密钥，长度只能是 16、24、32 字节（Java 在第一次读写加密字段时才构造，长度不对时那次读写
     * 报错；这里在读配置时检查）。
     */
    public function __construct(private string $key)
    {
        $this->cipher = match (strlen($key)) {
            16 => 'aes-128-ecb',
            24 => 'aes-192-ecb',
            32 => 'aes-256-ecb',
            default => throw new \InvalidArgumentException('字段加密的密钥只能是 16、24、32 字节'),
        };
    }

    /**
     * AES#encryptBase64：PKCS5 填充后加密，标准 Base64（带 `=`）。
     */
    public function encryptBase64(string $plain): string
    {
        $data = openssl_encrypt($plain, $this->cipher, $this->key, OPENSSL_RAW_DATA);
        if ($data === false) {
            throw new \RuntimeException('字段加密失败');
        }

        return base64_encode($data);
    }

    /**
     * AES#decryptStr：全是十六进制字符时按十六进制（奇数位前补 0），否则按 hutool Base64Decoder；结果按 UTF-8 解释。
     * 密文不合法、填充错误时抛异常（Java 抛 CryptoException 等，按系统异常处理）。
     */
    public function decryptStr(string $value): string
    {
        if (preg_match('/^[a-fA-F0-9]+\z/', $value) === 1) {
            $data = (string) hex2bin(strlen($value) % 2 === 1 ? '0' . $value : $value);
        } else {
            $data = self::hutoolBase64Decode($value);
        }
        if ($data === '') {
            return '';
        }
        if (strlen($data) % 16 !== 0) {
            throw new \UnexpectedValueException('密文长度不是 AES 块大小的整数倍');
        }
        $plain = openssl_decrypt($data, $this->cipher, $this->key, OPENSSL_RAW_DATA);
        if ($plain === false) {
            throw new \UnexpectedValueException('密文的 PKCS5 填充不正确');
        }

        return $plain;
    }

    /**
     * hutool 5.8.48 Base64Decoder#decode：同时认标准与 URL 安全字母表；跳过表外字节与 `=`（0x80 以上在 Java 是负字节，
     * 同样跳过），每 4 个有效字符一组，不足时按填充处理；0x7b 到 0x7f 超出解码表，Java 抛 ArrayIndexOutOfBoundsException。
     */
    public static function hutoolBase64Decode(string $in): string
    {
        $length = strlen($in);
        $pos = 0;
        $next = static function () use ($in, $length, &$pos): int {
            while ($pos < $length) {
                $byte = ord($in[$pos++]);
                if ($byte >= 0x80) {
                    continue;
                }
                if ($byte >= 0x7B) {
                    throw new \UnexpectedValueException(sprintf('Base64 解码表不含字节 0x%02x', $byte));
                }
                $decoded = self::decodeChar($byte);
                if ($decoded >= 0) {
                    return $decoded;
                }
            }

            return -2;
        };
        $out = '';
        while ($pos < $length) {
            $s0 = $next();
            $s1 = $next();
            $s2 = $next();
            $s3 = $next();
            if ($s1 !== -2) {
                $out .= chr((($s0 << 2) | ($s1 >> 4)) & 0xFF);
            }
            if ($s2 !== -2) {
                $out .= chr(((($s1 & 0xF) << 4) | ($s2 >> 2)) & 0xFF);
            }
            if ($s3 !== -2) {
                $out .= chr(((($s2 & 3) << 6) | $s3) & 0xFF);
            }
        }

        return $out;
    }

    /**
     * hutool Base64Decoder.DECODE_TABLE：字母表的值，`+`、`-` 为 62，`/`、`_` 为 63，其余（含 `=`）为负。
     */
    private static function decodeChar(int $byte): int
    {
        return match (true) {
            $byte >= 0x41 && $byte <= 0x5A => $byte - 0x41,
            $byte >= 0x61 && $byte <= 0x7A => $byte - 0x61 + 26,
            $byte >= 0x30 && $byte <= 0x39 => $byte - 0x30 + 52,
            $byte === 0x2B || $byte === 0x2D => 62,
            $byte === 0x2F || $byte === 0x5F => 63,
            default => -1,
        };
    }
}
