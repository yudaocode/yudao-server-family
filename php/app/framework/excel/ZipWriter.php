<?php

declare(strict_types=1);

namespace app\framework\excel;

/**
 * 最小的 ZIP 写出器：运行环境没有 ext-zip，用 gzdeflate 与 crc32 自己拼 ZIP（只写 DEFLATE 条目，条目内容整块在内存里）。
 */
final class ZipWriter
{
    /** DOS 时间 00:00:00、日期 1980-01-01。 */
    private const int DOS_TIME = 0;
    private const int DOS_DATE = 0x0021;

    /**
     * @param array<string, string> $entries 条目名 → 内容，按给定顺序写出
     */
    public static function build(array $entries): string
    {
        $body = '';
        $central = '';
        $count = 0;
        foreach ($entries as $name => $content) {
            $name = (string) $name;
            $crc = crc32($content);
            $compressed = gzdeflate($content, 6);
            if ($compressed === false) {
                throw new ExcelException('Excel 条目压缩失败: ' . $name);
            }
            $size = strlen($content);
            $compressedSize = strlen($compressed);
            $offset = strlen($body);
            // 通用标志位 bit 11：条目名是 UTF-8
            $common = pack('vvvvvVVVvv', 20, 0x0800, 8, self::DOS_TIME, self::DOS_DATE, $crc, $compressedSize, $size, strlen($name), 0);
            $body .= "PK\x03\x04" . $common . $name . $compressed;
            $central .= "PK\x01\x02" . pack('vvvvvvVVVvvvvvVV', 20, 20, 0x0800, 8, self::DOS_TIME, self::DOS_DATE, $crc, $compressedSize, $size, strlen($name), 0, 0, 0, 0, 0, $offset) . $name;
            $count++;
        }
        if ($count > 0xFFFF || strlen($body) + strlen($central) > 0xFFFFFFFF) {
            throw new ExcelException('Excel 文件过大，无法写成 ZIP');
        }

        return $body . $central . "PK\x05\x06" . pack('vvvvVVv', 0, 0, $count, $count, strlen($central), strlen($body), 0);
    }
}
