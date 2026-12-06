<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\filetype;

use app\infra\file\filetype\JavaStrings;

/**
 * filetype 用例表的读取：TSV 解码、corpus.zip（环境里没有 zip 扩展，按 stored/deflate 手工读取）、转义还原。
 *
 * 用例表由 Java 探针（JDK 17 + tika-core 3.3.1 + hutool-core）实跑生成：
 * - corpus.zip：合成的最小文件头语料（不含任何受版权保护的文件）
 * - detect_cases.tsv：语料 id、文件名（转义写法，`\N` 表示 null）、期望类型，对应 FileTypeUtils#getMineType(byte[], String)
 * - name_cases.tsv：仅文件名，对应 getMineType(String)
 * - ext_cases.tsv：类型串、期望扩展名（`\N` 为 Java 返回 null）、isImage、isScriptable
 * - xml_root_cases.tsv：XmlRootExtractor 对小片段的根元素结果
 * - magic_samples.tsv.gz：849 条 magic 中的 847 条（正则 x-ms-owner、x-dbf 由语料覆盖）各合成的命中样本及变体
 */
final class Fixtures
{
    public static function path(string $name): string
    {
        return dirname(__DIR__, 4) . '/fixtures/infra/file/filetype/' . $name;
    }

    public static function read(string $name): string
    {
        $raw = file_get_contents(self::path($name));
        if ($raw === false) {
            throw new \RuntimeException('无法读取用例文件 ' . $name);
        }

        return $raw;
    }

    /**
     * @return list<list<string>>
     */
    public static function tsv(string $name): array
    {
        return self::tsvRows(self::read($name));
    }

    /**
     * @return list<list<string>>
     */
    public static function tsvRows(string $raw): array
    {
        if (str_ends_with($raw, "\n")) {
            $raw = substr($raw, 0, -1);
        }
        $rows = [];
        foreach (explode("\n", $raw) as $line) {
            $rows[] = explode("\t", $line);
        }

        return $rows;
    }

    /**
     * 还原探针的转义：`\N` 为 null，`\\` 为反斜杠，`\uXXXX` 为 UTF-16 码元（代理对按码元成对出现；
     * Java 里孤立的代理项在 URI 与 isBlank 里按普通字符处理，这里变成 U+FFFD，效果一致）。
     */
    public static function unescape(string $s): ?string
    {
        if ($s === '\N') {
            return null;
        }
        $units = [];
        $n = strlen($s);
        for ($i = 0; $i < $n;) {
            if ($s[$i] !== '\\') {
                $size = 1;
                $cp = JavaStrings::decodeRune($s, $i, $size);
                foreach (JavaStrings::utf16Units(JavaStrings::chr($cp)) as $u) {
                    $units[] = $u;
                }
                $i += $size;

                continue;
            }
            $next = $s[$i + 1] ?? '';
            if ($next === '\\') {
                $units[] = 0x5C;
                $i += 2;
            } elseif ($next === 'u' && preg_match('/\A[0-9a-f]{4}\z/', substr($s, $i + 2, 4)) === 1) {
                $units[] = (int) hexdec(substr($s, $i + 2, 4));
                $i += 6;
            } else {
                throw new \RuntimeException('非法转义: ' . $s);
            }
        }

        return JavaStrings::fromUtf16Units($units);
    }

    /**
     * 读取 corpus.zip，键是去掉 `.bin` 后缀的文件名。
     *
     * @return array<string, string>
     */
    public static function corpus(): array
    {
        $raw = self::read('corpus.zip');
        $eocd = strrpos($raw, "PK\x05\x06");
        if ($eocd === false) {
            throw new \RuntimeException('corpus.zip 缺少中央目录结尾');
        }
        $end = unpack('vdisk/vcdDisk/ventriesDisk/ventries/VcdSize/VcdOffset', $raw, $eocd + 4);
        if ($end === false) {
            throw new \RuntimeException('corpus.zip 中央目录结尾损坏');
        }
        $files = [];
        $pos = (int) $end['cdOffset'];
        for ($k = 0; $k < $end['entries']; $k++) {
            $cd = unpack('Vsig/vmadeBy/vneed/vflags/vmethod/vtime/vdate/Vcrc/Vcsize/Vsize/vnameLen/vextraLen/vcommentLen/vdisk/vinternal/Vexternal/Voffset', $raw, $pos);
            if ($cd === false || $cd['sig'] !== 0x02014B50) {
                throw new \RuntimeException('corpus.zip 中央目录损坏');
            }
            $name = substr($raw, $pos + 46, $cd['nameLen']);
            $pos += 46 + $cd['nameLen'] + $cd['extraLen'] + $cd['commentLen'];
            $local = unpack('Vsig/vneed/vflags/vmethod/vtime/vdate/Vcrc/Vcsize/Vsize/vnameLen/vextraLen', $raw, $cd['offset']);
            if ($local === false || $local['sig'] !== 0x04034B50) {
                throw new \RuntimeException('corpus.zip 本地文件头损坏：' . $name);
            }
            $dataStart = $cd['offset'] + 30 + $local['nameLen'] + $local['extraLen'];
            $data = substr($raw, $dataStart, $cd['csize']);
            if ($cd['method'] === 8) {
                $data = gzinflate($data);
            } elseif ($cd['method'] !== 0) {
                throw new \RuntimeException('corpus.zip 不支持的压缩方法：' . $cd['method']);
            }
            if ($data === false) {
                throw new \RuntimeException('corpus.zip 解压失败：' . $name);
            }
            $files[str_ends_with($name, '.bin') ? substr($name, 0, -4) : $name] = $data;
        }

        return $files;
    }
}
