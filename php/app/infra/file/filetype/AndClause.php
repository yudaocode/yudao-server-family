<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * AndClause：全部满足。
 */
final class AndClause implements Clause
{
    /**
     * @param list<Clause> $clauses
     */
    public function __construct(private readonly array $clauses) {}

    public function evaluate(string $data): bool
    {
        foreach ($this->clauses as $sub) {
            if (!$sub->evaluate($data)) {
                return false;
            }
        }

        return true;
    }

    public function size(): int
    {
        $size = 0;
        foreach ($this->clauses as $sub) {
            $size += $sub->size();
        }

        return $size;
    }

    public function toString(): string
    {
        return 'and' . MagicMatch::joinClauses($this->clauses);
    }
}
