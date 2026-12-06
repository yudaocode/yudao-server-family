<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 MagicMatch：一条 `<match>`，由 MagicDetector 求值。
 */
final class MagicMatch implements Clause
{
    public function __construct(
        private readonly MediaType $mediaType,
        private readonly string $kind,
        private readonly ?string $offset,
        private readonly ?string $value,
        private readonly ?string $mask,
        private readonly MagicDetector $detector,
    ) {}

    /**
     * MagicMatch.eval：detector 命中时返回的是这条 magic 自己的类型，Java 用 `!= MediaType.OCTET_STREAM` 判断是否命中，
     * 所以类型本身就是 application/octet-stream 的 magic（如 host16 0x1F1F）永远不会命中。
     */
    public function evaluate(string $data): bool
    {
        return $this->detector->matches($data) && !$this->mediaType->equals(MediaType::octetStream());
    }

    public function size(): int
    {
        return $this->detector->getLength();
    }

    public function toString(): string
    {
        return $this->mediaType->toString() . ' ' . $this->kind . ' ' . ($this->offset ?? 'null') . ' '
            . ($this->value ?? 'null') . ' ' . ($this->mask ?? 'null');
    }

    /**
     * Java List/Arrays 的 toString：`[a, b]`。
     *
     * @param list<Clause> $clauses
     */
    public static function joinClauses(array $clauses): string
    {
        return '[' . implode(', ', array_map(static fn(Clause $c): string => $c->toString(), $clauses)) . ']';
    }
}
