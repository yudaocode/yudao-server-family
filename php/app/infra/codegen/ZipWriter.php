<?php

declare(strict_types=1);

namespace app\infra\codegen;

/**
 * 按 ZIP 格式打包（运行镜像没有 zip 扩展，用 zlib 的原始 DEFLATE 自己写）。对应 hutool ZipUtil.zip(OutputStream,
 * String[], InputStream[])：按给定顺序写入各文件，DEFLATED，不写目录项，文件名按 UTF-8（通用位标记第 11 位）。
 * 各条目的大小与 CRC 写在本地文件头里，不用数据描述符；不支持 ZIP64（单个文件与整个包都小于 4 GiB）。
 */
final class ZipWriter
{
    private const int VERSION = 20;
    private const int FLAG_UTF8 = 0x0800;
    private const int METHOD_DEFLATED = 8;

    /**
     * @param list<array{0: string, 1: string}> $files 路径与内容
     */
    public static function zip(array $files, \DateTimeInterface $modified): string
    {
        [$time, $date] = self::dosTime($modified);
        $body = '';
        $central = '';
        foreach ($files as [$name, $content]) {
            $compressed = gzdeflate($content);
            if ($compressed === false) {
                throw new \RuntimeException('压缩 ' . $name . ' 失败');
            }
            $crc = crc32($content);
            $offset = strlen($body);
            $fields = pack(
                'vvvvvVVVvv',
                self::VERSION,
                self::FLAG_UTF8,
                self::METHOD_DEFLATED,
                $time,
                $date,
                $crc,
                strlen($compressed),
                strlen($content),
                strlen($name),
                0,
            );
            $body .= pack('V', 0x04034b50) . $fields . $name . $compressed;
            $central .= pack('Vv', 0x02014b50, self::VERSION) . $fields . pack('vvvVV', 0, 0, 0, 0, $offset) . $name;
        }
        $count = count($files);

        return $body . $central . pack('VvvvvVVv', 0x06054b50, 0, 0, $count, $count, strlen($central), strlen($body), 0);
    }

    /**
     * MS-DOS 日期时间（2 秒精度，年份从 1980 起）。
     *
     * @return array{0: int, 1: int}
     */
    private static function dosTime(\DateTimeInterface $time): array
    {
        $year = max(1980, (int) $time->format('Y'));

        return [
            ((int) $time->format('G') << 11) | ((int) $time->format('i') << 5) | intdiv((int) $time->format('s'), 2),
            (($year - 1980) << 9) | ((int) $time->format('n') << 5) | (int) $time->format('j'),
        ];
    }
}
