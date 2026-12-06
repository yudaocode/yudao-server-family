<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * OrClause：任一满足。
 */
final class OrClause implements Clause
{
    /**
     * @param list<Clause> $clauses
     */
    public function __construct(private readonly array $clauses) {}

    public function evaluate(string $data): bool
    {
        foreach ($this->clauses as $sub) {
            if ($sub->evaluate($data)) {
                return true;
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
        return 'or' . MagicMatch::joinClauses($this->clauses);
    }
}
