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
        self::assertSame(['a.com', 'null', 'b.com'], TenantDO::splitWebsites('a.com,null,,b.com'));
        self::assertSame([], TenantDO::splitWebsites(''));
        self::assertNull(TenantDO::splitWebsites(null));
    }
}
