<?php

declare(strict_types=1);

namespace tests\Unit\infra\codegen;

use app\infra\codegen\ZipWriter;
use PHPUnit\Framework\TestCase;

/**
 * 按 ZIP 格式逐项解析写出的包：本地文件头、DEFLATE 内容与 CRC、中央目录与目录结束记录。
 */
final class ZipWriterTest extends TestCase
{
    public function testZip(): void
    {
        $files = [['php/app/demo/a/ADO.php', "<?php\n中文\n"], ['sql/sql.sql', str_repeat('INSERT;', 100)], ['空.txt', '']];
        $zip = ZipWriter::zip($files, new \DateTimeImmutable('2026-12-08 13:45:31'));
        $offset = 0;
        foreach ($files as [$name, $content]) {
            $header = unpack('Vsig/vversion/vflags/vmethod/vtime/vdate/Vcrc/Vcsize/Vusize/vnameLength/vextraLength', $zip, $offset);
            self::assertIsArray($header);
            self::assertSame([0x04034b50, 20, 0x0800, 8], [$header['sig'], $header['version'], $header['flags'], $header['method']]);
            self::assertSame((13 << 11) | (45 << 5) | 15, $header['time']);
            self::assertSame(((2026 - 1980) << 9) | (12 << 5) | 8, $header['date']);
            self::assertSame($name, substr($zip, $offset + 30, $header['nameLength']));
            self::assertSame(0, $header['extraLength']);
            $data = substr($zip, $offset + 30 + $header['nameLength'], $header['csize']);
            self::assertSame($content, gzinflate($data));
            self::assertSame([crc32($content), strlen($content)], [$header['crc'], $header['usize']]);
            $offset += 30 + $header['nameLength'] + $header['csize'];
        }
        $centralOffset = $offset;
        foreach ($files as $index => [$name]) {
            $entry = unpack('Vsig/vmadeBy/vversion/vflags/vmethod/vtime/vdate/Vcrc/Vcsize/Vusize/vnameLength/vextraLength/vcommentLength/vdisk/vinternal/Vexternal/Voffset', $zip, $offset);
            self::assertIsArray($entry);
            self::assertSame([0x02014b50, 8, 0], [$entry['sig'], $entry['method'], $entry['commentLength']]);
            self::assertSame($name, substr($zip, $offset + 46, $entry['nameLength']));
            if ($index === 0) {
                self::assertSame(0, $entry['offset']);
            }
            $offset += 46 + $entry['nameLength'];
        }
        $end = unpack('Vsig/vdisk/vcdDisk/ventries/vtotal/VcdSize/VcdOffset/vcommentLength', $zip, $offset);
        self::assertIsArray($end);
        self::assertSame([0x06054b50, 3, 3, $offset - $centralOffset, $centralOffset, 0], [
            $end['sig'], $end['entries'], $end['total'], $end['cdSize'], $end['cdOffset'], $end['commentLength'],
        ]);
        self::assertSame(strlen($zip), $offset + 22);
    }
}
