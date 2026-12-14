<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 邮件头的编码与折行（同 Go `mail/header.go`）。目标是与固定 Java 基线（Hutool 6.0.0-M22 + Angus Mail 2.0.5）发出的邮件头
 * 有相同的折行位置：宽度 76、在连续空白的起点折行、地址整个换行并以制表符续行。按观察到的规则独立实现，没有移植
 * Jakarta Mail 源码。编码字一律用 UTF-8 的 B 编码（Java 在 ASCII 占多数时选 Q 编码，编码字的切分也不同），解码结果相同。
 */
final class MailHeaders
{
    /** 折行的目标宽度（Java 实跑同为 76）。 */
    public const int LINE_LIMIT = 76;

    /**
     * 含控制字符（制表符除外）或非 ASCII 字节时要编码；CR、LF 也编码，避免邮件头注入。
     */
    public static function needsEncoding(string $text): bool
    {
        return preg_match('/[\x00-\x08\x0A-\x1F\x7F-\xFF]/', $text) === 1;
    }

    /**
     * 把文本编码成一组不超过 75 个字符的 UTF-8 B 编码字，用空格连接；首个编码字按 used 留出本行已用的宽度。多字节字符
     * 不拆开。
     */
    public static function encodeWords(int $used, string $text): string
    {
        $overhead = strlen('=?UTF-8?B?') + strlen('?=');
        $avail = self::LINE_LIMIT - $used;
        $words = [];
        while ($text !== '') {
            // 编码后的长度是 overhead + 4*ceil(n/3)，取能放下的最大字节数，再退到字符边界
            $maxBytes = max(intdiv($avail - $overhead, 4) * 3, 1);
            $length = strlen($text);
            $n = min($maxBytes, $length);
            while ($n < $length && $n > 0 && !self::isRuneStart(ord($text[$n]))) {
                --$n;
            }
            if ($n === 0) { // 单个字符超过可用宽度：整个字符单独成字
                $n = 1;
                while ($n < $length && !self::isRuneStart(ord($text[$n]))) {
                    ++$n;
                }
            }
            $words[] = '=?UTF-8?B?' . base64_encode(substr($text, 0, $n)) . '?=';
            $text = substr($text, $n);
            $avail = self::LINE_LIMIT - 1; // 之后的编码字折到以空格开头的新行
        }

        return implode(' ', $words);
    }

    private static function isRuneStart(int $byte): bool
    {
        return ($byte & 0xC0) !== 0x80;
    }

    /**
     * 去掉末尾的空白；本行放不下（已用 used 个字符，宽度 76）时在空白处折行：CRLF 之后保留原来的那个空白字符，新行已用
     * 1 个字符。没有可折的空白时余下部分整段保留。
     */
    public static function foldText(int $used, string $text): string
    {
        $text = rtrim($text, " \t\r\n");
        $out = '';
        $afterSpace = false;
        while ($used + strlen($text) > self::LINE_LIMIT) {
            $cut = self::foldPoint($text, self::LINE_LIMIT - $used, $afterSpace);
            if ($cut < 0) {
                break;
            }
            $out .= substr($text, 0, $cut) . "\r\n" . $text[$cut];
            $text = substr($text, $cut + 1);
            $used = 1;
            $afterSpace = true;
        }

        return $out . $text;
    }

    /**
     * 折行位置是一段连续空白（空格、制表符）的第一个字符：取位置不超过 width 的最后一个，都超过时取第一个，没有空白时
     * 为 -1。afterSpace 表示 text 之前紧挨着空白（那时开头的空白不算新的一段）。
     */
    private static function foldPoint(string $text, int $width, bool $afterSpace): int
    {
        $cut = -1;
        $length = strlen($text);
        for ($i = 0; $i < $length; ++$i) {
            $space = $text[$i] === ' ' || $text[$i] === "\t";
            if ($space && !$afterSpace) {
                if ($i > $width && $cut >= 0) {
                    break;
                }
                $cut = $i;
                if ($i > $width) {
                    break;
                }
            }
            $afterSpace = $space;
        }

        return $cut;
    }

    /**
     * 主题：需要时编码，再按 `Subject: ` 之后的宽度折行。
     */
    public static function subject(string $subject): string
    {
        $used = strlen('Subject: ');

        return self::foldText($used, self::needsEncoding($subject) ? self::encodeWords($used, $subject) : $subject);
    }

    /**
     * 一个地址：没有名称时只有地址（与 Java 相同，不加尖括号）；名称需要编码时用编码字，含 RFC 5322 特殊字符的 ASCII
     * 名称加引号。
     */
    public static function address(string $name, string $address): string
    {
        if ($name === '') {
            return $address;
        }
        $phrase = match (true) {
            self::needsEncoding($name) => self::encodeWords(0, $name),
            strpbrk($name, '()<>@,;:\\".[]') !== false => '"' . strtr($name, ['\\' => '\\\\', '"' => '\\"']) . '"',
            default => $name,
        };

        return $phrase . ' <' . $address . '>';
    }

    /**
     * 地址列表：用 `, ` 连接；某个地址（自身先折行）的第一行放不下时，去掉前面逗号后的空格，整个地址换到以制表符开头的
     * 新行（制表符按 8 个字符计宽）。
     *
     * @param list<string> $addresses
     */
    public static function addressList(int $used, array $addresses): string
    {
        $out = '';
        foreach ($addresses as $i => $address) {
            if ($i > 0) {
                $out .= ', ';
                $used += 2;
            }
            $text = self::foldText(0, $address);
            $newline = strpos($text, "\r\n");
            $firstLine = $newline === false ? $text : substr($text, 0, $newline);
            if ($used + strlen($firstLine) > self::LINE_LIMIT) {
                if (str_ends_with($out, ' ')) {
                    $out = substr($out, 0, -1);
                }
                $out .= "\r\n\t";
                $used = 8;
            }
            $out .= $text;
            if ($newline !== false) {
                $used = strlen($text) - (int) strrpos($text, "\r\n") - 2;
            } else {
                $used += strlen($text);
            }
        }

        return $out;
    }
}
