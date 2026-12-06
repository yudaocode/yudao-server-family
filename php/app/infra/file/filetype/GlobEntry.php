<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * 一条复杂 glob：key 是 Java 正则文本（用于排序与冲突判断），regex 是它翻译后的 PCRE 等价物。
 */
final class GlobEntry
{
    public function __construct(
        public readonly string $key,
        public readonly CompiledRegex $regex,
        public MimeType $typ,
    ) {}
}
