<?php

declare(strict_types=1);

namespace tests\Unit\system\tenant;

use app\system\tenant\TenantDO;
use PHPUnit\Framework\TestCase;

/**
 * system_tenant.websites（StringListTypeHandler）：写入 Hutool CollUtil.join，读取 StrUtil.splitTrim。
 */
final class TenantWebsitesTest extends TestCase
{
    public function testJoinKeepsNullAsText(): void
    {
        // StrJoiner 默认 NullMode.NULL_STRING：null 成员写成文本 null，空串成员写成空段
        self::assertSame('a.com,null,,b.com', TenantDO::joinWebsites(['a.com', null, '', 'b.com']));
        self::assertSame('null', TenantDO::joinWebsites([null]));
        self::assertSame('', TenantDO::joinWebsites([]));
        self::assertNull(TenantDO::joinWebsites(null));
    }

    public function testSplitTrimDropsEmptySegments(): void
    {
        // 读回时文本 null 是普通域名，空段被丢弃
        self::assertSame(['a.com', 'null', 'b.com'], self::websites('a.com,null,,b.com'));
        self::assertSame([], self::websites(''));
        self::assertNull(self::websites(null));
        // 首尾按 Hutool 空白去掉，全角空格、不换行空格也算
        self::assertSame(['a.com', 'b.com'], self::websites("\u{3000}a.com ,\u{00A0}b.com\u{3000},\u{3000}"));
    }

    /**
     * @return list<string>|null
     */
    private static function websites(?string $text): ?array
    {
        $row = ['id' => 1, 'name' => '租户', 'status' => 0, 'websites' => $text, 'expire_time' => '2099-01-01 00:00:00'];

        return TenantDO::fromRow($row, new \DateTimeZone('Asia/Shanghai'))->websites;
    }
}
