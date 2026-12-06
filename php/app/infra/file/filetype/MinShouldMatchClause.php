<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * MinShouldMatchClause：至少 min 条满足。
 */
final class MinShouldMatchClause implements Clause
{
    /**
     * @param list<Clause> $clauses
     */
    public function __construct(private readonly int $min, private readonly array $clauses) {}

    public function evaluate(string $data): bool
    {
        $matches = 0;
        foreach ($this->clauses as $sub) {
            if ($sub->evaluate($data)) {
                $matches++;
                if ($matches >= $this->min) {
                    return true;
                }
            }
        }

        return false;
    }

    public function size(): int
    {
        $size = 0;
        foreach ($this->clauses as $sub) {
            $size = max($size, $sub->size());
        }

        return $size;
    }

    public function toString(): string
    {
        return 'minShouldMatch (min: ' . $this->min . ') ' . MagicMatch::joinClauses($this->clauses);
    }
}
