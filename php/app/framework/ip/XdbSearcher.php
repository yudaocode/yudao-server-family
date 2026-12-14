<?php

// Copyright 2022 The Ip2Region Authors. All rights reserved.
// Use of this source code is governed by a Apache2.0-style
// license that can be found in the LICENSE file.
//
// @Author Lion <chenxin619315@gmail.com>
// @Date   2022/06/21
//
// 改写说明（Apache License 2.0 第 4 条）：移植自 ip2region 公开提交 fd0a6e09f4b0d38de77c19226392c33b2a69077a 的
// binding/php/XdbSearcher.class.php（SHA-256 21f61d96aab99818c52376a506376f9114a92593af08c4937ecbc7d865c63699，
// https://github.com/lionsoul2014/ip2region/blob/fd0a6e09f4b0d38de77c19226392c33b2a69077a/binding/php/XdbSearcher.class.php）。
// 保留按整数 IP 查询的向量索引定位与段索引二分查找；改动为：加命名空间与类型声明（同时去掉 PHP 8.4 弃用的 `${var}`
// 字符串插值）；只保留 newWithFileOnly、newWithBuffer 两种构造；去掉字符串入口（PHP ip2long 的规则与 Java 绑定的
// checkIP 不同，字符串在 IPUtils 里按 Java 规则转成整数）与 32 位平台分支；读取失败、找不到时抛 RuntimeException
// 或返回 null 的语义不变，修正原「打开文件失败」把文件名当作异常码的写法。许可全文见同目录 LICENSE.ip2region。

declare(strict_types=1);

namespace app\framework\ip;

/**
 * ip2region v2 XDB 查询器（官方 PHP 绑定的移植，见文件头）：按无符号 32 位整数 IP 查区域字段。
 */
final class XdbSearcher
{
    public const int HEADER_INFO_LENGTH = 256;
    public const int VECTOR_INDEX_COLS = 256;
    public const int VECTOR_INDEX_SIZE = 8;
    public const int SEGMENT_INDEX_SIZE = 14;

    /** @var resource|null xdb 文件句柄（文件模式） */
    private $handle;

    private int $ioCount = 0;

    /**
     * @param resource|null $handle
     */
    private function __construct($handle, private readonly ?string $contentBuff)
    {
        $this->handle = $handle;
    }

    /**
     * 完全基于文件的查询：每次查询从文件读取向量索引、段索引与区域数据。
     */
    public static function newWithFileOnly(string $dbFile): self
    {
        $handle = fopen($dbFile, 'rb');
        if ($handle === false) {
            throw new \RuntimeException("failed to open xdb file '" . $dbFile . "'");
        }

        return new self($handle, null);
    }

    /**
     * 整个 xdb 内容已在内存里（Java IPUtils 的 Searcher.newWithBuffer）。
     */
    public static function newWithBuffer(string $contentBuff): self
    {
        return new self(null, $contentBuff);
    }

    public function close(): void
    {
        if ($this->handle !== null) {
            fclose($this->handle);
            $this->handle = null;
        }
    }

    public function getIOCount(): int
    {
        return $this->ioCount;
    }

    /**
     * 查找无符号 32 位整数 IP 的区域字段，找不到时返回 null。
     */
    public function search(int $ip): ?string
    {
        if ($ip < 0 || $ip > 0xFFFFFFFF) {
            throw new \RuntimeException('invalid ip address `' . $ip . '`');
        }
        // reset the global counter
        $this->ioCount = 0;

        // locate the segment index block based on the vector index
        $il0 = ($ip >> 24) & 0xFF;
        $il1 = ($ip >> 16) & 0xFF;
        $idx = $il0 * self::VECTOR_INDEX_COLS * self::VECTOR_INDEX_SIZE + $il1 * self::VECTOR_INDEX_SIZE;
        $buff = $this->read(self::HEADER_INFO_LENGTH + $idx, 8);
        if ($buff === null) {
            throw new \RuntimeException('failed to read vector index at ' . $idx);
        }
        $sPtr = self::getLong($buff, 0);
        $ePtr = self::getLong($buff, 4);

        // binary search the segment index to get the region info
        $dataLen = 0;
        $dataPtr = null;
        $l = 0;
        $h = intdiv($ePtr - $sPtr, self::SEGMENT_INDEX_SIZE);
        while ($l <= $h) {
            $m = ($l + $h) >> 1;
            $p = $sPtr + $m * self::SEGMENT_INDEX_SIZE;

            // read the segment index
            $buff = $this->read($p, self::SEGMENT_INDEX_SIZE);
            if ($buff === null) {
                throw new \RuntimeException('failed to read segment index at ' . $p);
            }

            $sip = self::getLong($buff, 0);
            if ($ip < $sip) {
                $h = $m - 1;
            } else {
                $eip = self::getLong($buff, 4);
                if ($ip > $eip) {
                    $l = $m + 1;
                } else {
                    $dataLen = self::getShort($buff, 8);
                    $dataPtr = self::getLong($buff, 10);
                    break;
                }
            }
        }

        // match nothing interception.
        if ($dataPtr === null) {
            return null;
        }

        // load and return the region data
        return $this->read($dataPtr, $dataLen);
    }

    /**
     * read specified bytes from the specified index；读不全时返回 null。
     */
    private function read(int $offset, int $len): ?string
    {
        // check the in-memory buffer first
        if ($this->contentBuff !== null) {
            $buff = substr($this->contentBuff, $offset, $len);

            return strlen($buff) === $len ? $buff : null;
        }
        if ($this->handle === null) {
            throw new \RuntimeException('xdb searcher is closed');
        }

        // read from the file
        if (fseek($this->handle, $offset) === -1) {
            return null;
        }
        $this->ioCount++;
        if ($len <= 0) {
            return $len === 0 ? '' : null;
        }
        $buff = fread($this->handle, $len);
        if ($buff === false || strlen($buff) !== $len) {
            return null;
        }

        return $buff;
    }

    /**
     * read a 4bytes long (little endian, unsigned) from a byte buffer
     */
    public static function getLong(string $b, int $idx): int
    {
        return ord($b[$idx]) | (ord($b[$idx + 1]) << 8) | (ord($b[$idx + 2]) << 16) | (ord($b[$idx + 3]) << 24);
    }

    /**
     * read a 2bytes short (little endian, unsigned) from a byte buffer
     */
    public static function getShort(string $b, int $idx): int
    {
        return ord($b[$idx]) | (ord($b[$idx + 1]) << 8);
    }
}
