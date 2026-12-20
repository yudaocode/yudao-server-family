<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 MagicDetector：在字节流的偏移区间里查找固定字节、带掩码的字节或正则。
 */
final class MagicDetector
{
    /** 正则类型固定读取的窗口大小（8KB）。 */
    private const int REGEX_MAGIC_LENGTH = 8 * 1024;

    private readonly int $length;

    private readonly int $patternLength;

    private readonly string $pattern;

    private readonly string $mask;

    /** 掩码全为 0xFF 且不忽略大小写：可以直接按字节串查找。 */
    private readonly bool $exact;

    private readonly bool $maskAll;

    private ?CompiledRegex $regex = null;

    /** 正则与 special 二选一：special 是 PCRE 之外手写的等价实现（反向引用、环视）。 */
    private ?\Closure $special = null;

    /**
     * MagicDetector 构造器：pattern 先按 mask 取位，长度取 pattern 与 mask 的较大者。
     */
    public function __construct(
        string $pattern,
        string $mask,
        private readonly bool $isRegex,
        private readonly bool $ignoreCase,
        private readonly int $offsetBegin,
        private readonly int $offsetEnd,
    ) {
        if ($offsetBegin < 0 || $offsetEnd < $offsetBegin) {
            throw new \RuntimeException(sprintf('filetype: Invalid offset range: [%d,%d]', $offsetBegin, $offsetEnd));
        }
        $patternLength = max(strlen($pattern), strlen($mask));
        $this->patternLength = $patternLength;
        $this->length = $isRegex ? self::REGEX_MAGIC_LENGTH : $patternLength;
        $fullMask = $mask . str_repeat("\xFF", $patternLength - strlen($mask));
        $this->mask = $fullMask;
        $this->maskAll = $fullMask === str_repeat("\xFF", $patternLength);
        $this->pattern = str_pad($pattern, $patternLength, "\x00") & $fullMask;
        $this->exact = $this->maskAll && !$ignoreCase;
        if ($isRegex) {
            $this->compileRegex();
        }
    }

    private function compileRegex(): void
    {
        // Java 里是 new String(pattern, UTF_8)；非法字节按替换字符处理，与 StringUtils 的解码行为一致
        $text = $this->pattern;
        try {
            $re = RegexUtils::compile($text, false, false);
            if ($this->ignoreCase) {
                $re = RegexUtils::compile('(?i)' . $text, false, false);
            }
            $this->regex = $re;

            return;
        } catch (UnsupportedRegexException) {
            // 落到手写实现
        }
        if (str_contains($text, '.{43}\1')) {
            $this->special = self::matchMsOwner(...);
        } elseif (str_contains($text, '(?<=[\x00][^\x00]{0,10})')) {
            $this->special = self::matchDbf(...);
        } else {
            throw new \RuntimeException('filetype: 无法翻译的正则 ' . $text);
        }
    }

    /**
     * application/x-ms-owner 的正则 `(?s)^([\x05-\x0F])[\x00\x20-\x7E]{10}.{43}\1\x00` 的手写等价（含反向引用）。
     */
    private static function matchMsOwner(string $b): bool
    {
        if (strlen($b) < 56) {
            return false;
        }
        $b0 = ord($b[0]);
        if ($b0 < 0x05 || $b0 > 0x0F) {
            return false;
        }
        for ($k = 1; $k <= 10; $k++) {
            $v = ord($b[$k]);
            if ($v !== 0 && ($v < 0x20 || $v > 0x7E)) {
                return false;
            }
        }

        return ord($b[54]) === $b0 && $b[55] === "\x00";
    }

    /**
     * application/x-dbf 的正则（含 `(?<=[\x00][^\x00]{0,10})` 环视）的手写等价：首字节取自固定集合，第 3、4 字节在给定范围，
     * 偏移 8-11 处的两组二选一，偏移 43 前的最近一个 0 与它之间不超过 10 个非 0 字节，偏移 43 处是 A-Z、@ 或 +。
     */
    private static function matchDbf(string $b): bool
    {
        if (strlen($b) < 44) {
            return false;
        }
        if (!in_array(ord($b[0]), [0x02, 0x03, 0x30, 0x31, 0x32, 0x43, 0x63, 0x83, 0x8B, 0xCB, 0xF5, 0xE5, 0xFB], true)) {
            return false;
        }
        $b2 = ord($b[2]);
        $b3 = ord($b[3]);
        if ($b2 < 0x01 || $b2 > 0x0C || $b3 < 0x01 || $b3 > 0x1F) {
            return false;
        }
        if (!(ord($b[9]) !== 0 || ord($b[8]) >= 0x41)) {
            return false;
        }
        if (!((ord($b[10]) !== 0 && ord($b[10]) !== 1) || ord($b[11]) !== 0)) {
            return false;
        }
        // 偏移 43 前最近的一个 0 的位置；它与偏移 43 之间不超过 10 个非 0 字节
        $zero = 42;
        while ($zero >= 0 && $b[$zero] !== "\x00") {
            $zero--;
        }
        if ($zero < 0 || 42 - $zero > 10) {
            return false;
        }
        $c = ord($b[43]);

        return ($c >= 0x41 && $c <= 0x5A) || $c === 0x40 || $c === 0x2B;
    }

    public function getLength(): int
    {
        return $this->patternLength;
    }

    /**
     * MagicDetector.detect 返回非 octet-stream：$data 是 magic 头部（最多 64KB）。
     * 与 Java 一样，缓冲区按「窗口 + 偏移区间」分配并以 0 补齐，正则会在补齐的 0 上继续匹配。
     */
    public function matches(string $data): bool
    {
        $dataLen = strlen($data);
        if ($dataLen < $this->offsetBegin) {
            return false;
        }
        $span = $this->offsetEnd - $this->offsetBegin;
        if ($this->isRegex) {
            return $this->matchRegex($data, $span);
        }
        if ($dataLen - $this->offsetBegin < $this->length) {
            return false;
        }
        if ($span === 0) {
            return $this->windowMatches(substr($data, $this->offsetBegin, $this->length));
        }
        $buf = self::pad(substr($data, $this->offsetBegin, $this->length + $span), $this->length + $span);
        if ($this->exact) {
            return str_contains($buf, $this->pattern);
        }
        for ($i = 0; $i <= $span; $i++) {
            if ($this->windowMatches(substr($buf, $i, $this->length))) {
                return true;
            }
        }

        return false;
    }

    private static function pad(string $s, int $size): string
    {
        $len = strlen($s);

        return $len < $size ? $s . str_repeat("\x00", $size - $len) : $s;
    }

    /**
     * 窗口与 pattern 在掩码下逐字节比较；ignoreCase 时窗口里的 A-Z 先折成小写（Java 里按有符号字节比较，高位字节不受影响）。
     */
    private function windowMatches(string $window): bool
    {
        $x = $this->maskAll ? $window : $window & $this->mask;
        if ($this->ignoreCase) {
            $x = strtolower($x);
        }

        return $x === $this->pattern;
    }

    /**
     * 对应 Java 的 ISO_8859_1 解码加 region(i, length+i).lookingAt()：每个字节当作一个 Latin-1 字符。
     */
    private function matchRegex(string $data, int $span): bool
    {
        $length = $this->length;
        if ($span === 0) {
            return $this->windowRegex(self::pad(substr($data, $this->offsetBegin, $length), $length));
        }
        $buf = self::pad(substr($data, $this->offsetBegin, $length + $span), $length + $span);
        $regex = $this->regex;
        if ($regex !== null && $regex->canSearch()) {
            // 没有位置断言时，窗口内的匹配等价于缓冲区内起点不超过 $span 的最左匹配；
            // 匹配超出窗口末尾（极长的匹配）时退回逐个窗口比较
            $found = $regex->find($buf);
            if ($found === null || $found[0] > $span) {
                return false;
            }
            if ($found[1] <= $length) {
                return true;
            }
        }
        for ($i = 0; $i <= $span; $i++) {
            if ($this->windowRegex(substr($buf, $i, $length))) {
                return true;
            }
        }

        return false;
    }

    private function windowRegex(string $window): bool
    {
        if ($this->special !== null) {
            return ($this->special)($window);
        }
        if ($this->regex === null) {
            return false;
        }

        return $this->regex->matches($window);
    }
}
