<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * java.math.BigDecimal 的文本运算（同 Go `bigDec`）：值为 ±digits × 10^-scale，digits 是去掉前导 0 的十进制数字。
 * 镜像里没有 bcmath、gmp，取整与 64 位回绕都按十进制文本逐位计算。
 */
final readonly class BigDec
{
    /** 数字文本的长度上限，更长的不按 BigDecimal 处理（回调接口不需要登录，避免超长数字拖慢解析）。 */
    public const int MAX_TEXT = 4096;

    /** 写成不带指数的文本时允许的小数位数 / 补零个数，超出时退回 BigDecimal#toString。 */
    private const int MAX_PLAIN_SCALE = 100_000;

    private function __construct(
        public bool $negative,
        public string $digits,
        public int $scale,
    ) {}

    public static function parse(string $text): ?self
    {
        if (strlen($text) > self::MAX_TEXT
            || preg_match('/^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?\z/', $text, $match) !== 1) {
            return null;
        }
        $fraction = $match[3] ?? '';
        $digits = ltrim($match[2] . $fraction, '0');
        $scale = strlen($fraction);
        if (($match[4] ?? '') !== '') {
            $exponent = $match[4];
            $magnitude = ltrim(ltrim($exponent, '+-'), '0');
            if (strlen($magnitude) > 10 || (int) $magnitude > 2147483647) {
                return null;
            }
            $scale -= (int) $exponent;
        }

        return new self($match[1] === '-' && $digits !== '', $digits === '' ? '0' : $digits, $scale);
    }

    /**
     * BigDecimal#toString。
     */
    public function javaString(): string
    {
        $sign = $this->negative ? '-' : '';
        $digits = $this->digits;
        $scale = $this->scale;
        if ($scale === 0) {
            return $sign . $digits;
        }
        $length = strlen($digits);
        $adjusted = -$scale + ($length - 1);
        if ($scale > 0 && $adjusted >= -6) {
            $pad = $scale - $length;
            if ($pad >= 0) {
                return $sign . '0.' . str_repeat('0', $pad) . $digits;
            }

            return $sign . substr($digits, 0, $length - $scale) . '.' . substr($digits, $length - $scale);
        }
        $text = $digits[0] . ($length > 1 ? '.' . substr($digits, 1) : '') . 'E' . ($adjusted >= 0 ? '+' : '');

        return $sign . $text . $adjusted;
    }

    /**
     * NumberUtil.toStr(BigDecimal, true)：stripTrailingZeros().toPlainString()。
     */
    public function strippedPlain(): string
    {
        if ($this->digits === '0') {
            return '0';
        }
        $sign = $this->negative ? '-' : '';
        $digits = rtrim($this->digits, '0');
        $scale = $this->scale - (strlen($this->digits) - strlen($digits));
        if ($scale > self::MAX_PLAIN_SCALE || -$scale > self::MAX_PLAIN_SCALE) {
            return $this->javaString();
        }
        $length = strlen($digits);
        if ($scale <= 0) {
            return $sign . $digits . str_repeat('0', -$scale);
        }
        if ($scale >= $length) {
            return $sign . '0.' . str_repeat('0', $scale - $length) . $digits;
        }

        return $sign . substr($digits, 0, $length - $scale) . '.' . substr($digits, $length - $scale);
    }

    /**
     * Number#longValue：小数向零取整后取低 64 位。
     */
    public function longValue(): int
    {
        $digits = $this->digits;
        if ($this->scale > 0) {
            $digits = $this->scale >= strlen($digits) ? '0' : substr($digits, 0, strlen($digits) - $this->scale);
        } elseif ($this->scale < 0) {
            // 乘以 10^k，k 不小于 64 时低 64 位恒为 0
            if (-$this->scale >= 64) {
                return 0;
            }
            $digits .= str_repeat('0', -$this->scale);
        }

        return self::wrapInt64($this->negative, $digits, 10);
    }

    /**
     * 任意长度的数字文本取低 64 位（补码），按高低各 32 位逐位乘加，不经过浮点。
     */
    public static function wrapInt64(bool $negative, string $digits, int $radix): int
    {
        $high = 0;
        $low = 0;
        $length = strlen($digits);
        for ($i = 0; $i < $length; $i++) {
            $low = $low * $radix + (int) hexdec($digits[$i]);
            $carry = $low >> 32;
            $low &= 0xFFFFFFFF;
            $high = ($high * $radix + $carry) & 0xFFFFFFFF;
        }
        if ($negative) {
            $low = (0x100000000 - $low) & 0xFFFFFFFF;
            $high = (0xFFFFFFFF - $high + ($low === 0 ? 1 : 0)) & 0xFFFFFFFF;
        }
        if ($high >= 0x80000000) {
            $high -= 0x100000000;
        }

        return ($high << 32) | $low;
    }
}
