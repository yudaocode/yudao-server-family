<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * 一条翻译好的 PCRE 正则。anchored 从字符串起点开始匹配（对应 Matcher.lookingAt，或加 `\z` 后对应 String.matches）；
 * search 是不带任何锚点的同一正则，只在原正则没有 `^`、`$`、`\b` 等位置断言时提供，用于在较长的缓冲区里找最左匹配。
 */
final class CompiledRegex
{
    public function __construct(
        private readonly string $anchored,
        private readonly ?string $search,
    ) {}

    public function canSearch(): bool
    {
        return $this->search !== null;
    }

    /**
     * 从 $subject 起点匹配。PCRE 回溯或 JIT 栈超限时抛出 RuntimeException。
     */
    public function matches(string $subject): bool
    {
        $r = preg_match($this->anchored, $subject);
        if ($r === false) {
            throw new \RuntimeException('filetype: 正则匹配失败：' . preg_last_error_msg());
        }

        return $r === 1;
    }

    /**
     * 在 $subject 里找最左匹配，返回 [起点, 长度]；没有匹配返回 null。只能在 canSearch() 为真时调用。
     *
     * @return array{0: int, 1: int}|null
     */
    public function find(string $subject): ?array
    {
        if ($this->search === null) {
            throw new \LogicException('filetype: 带位置断言的正则不能做搜索');
        }
        $r = preg_match($this->search, $subject, $m, PREG_OFFSET_CAPTURE);
        if ($r === false) {
            throw new \RuntimeException('filetype: 正则匹配失败：' . preg_last_error_msg());
        }
        if ($r !== 1) {
            return null;
        }

        return [$m[0][1], strlen($m[0][0])];
    }
}
