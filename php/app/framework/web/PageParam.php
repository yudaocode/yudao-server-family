<?php

declare(strict_types=1);

namespace app\framework\web;

use think\db\BaseQuery;

/**
 * Java PageParam：pageNo 从 1 开始，pageSize 默认 10；PAGE_SIZE_NONE（-1）不分页、查全部。
 *
 * noNull、sizeNull 表示请求显式传了空值（如 `pageNo=`），Spring 绑定为 null；只有不做 @Valid 校验的接口会走到分页，
 * 这时 MyBatisUtils#buildPage 拆箱 NPE（系统异常）。
 */
final readonly class PageParam
{
    public const int PAGE_SIZE_NONE = -1;

    public function __construct(
        public int $pageNo = 1,
        public int $pageSize = 10,
        public bool $noNull = false,
        public bool $sizeNull = false,
    ) {}

    /**
     * 执行分页查询，对应 MyBatis-Plus 分页插件 + BaseMapperX#selectPage：先 COUNT，为 0 时不查列表；PAGE_SIZE_NONE 时
     * 查全部、总数取列表长度；pageNo 小于 1 时偏移按 0；pageSize 为 0 时列表为空；pageSize 为其它负数时不统计总数、
     * 不加 LIMIT，查全部、总数为 0（与 Go `web.Paginate` 一致）。
     *
     * @param \Closure(): BaseQuery $query 每次返回一个新的、已经加好条件的查询
     * @param array<string, string> $order 列 → asc / desc
     * @return array{0: int, 1: list<array<string, mixed>>} 总数与行
     */
    public function paginate(\Closure $query, array $order): array
    {
        if ($this->pageSize === self::PAGE_SIZE_NONE && !$this->sizeNull) {
            $rows = self::rows($query()->order($order));

            return [count($rows), $rows];
        }
        if ($this->sizeNull || $this->noNull) {
            throw new \RuntimeException('分页参数为 null（MyBatisUtils#buildPage 拆箱 NPE）');
        }
        if ($this->pageSize < 0) {
            return [0, self::rows($query()->order($order))];
        }
        $total = (int) $query()->count();
        if ($total === 0 || $this->pageSize === 0) {
            return [$total, []];
        }
        $offset = $this->pageNo > 0 ? ($this->pageNo - 1) * $this->pageSize : 0;

        return [$total, self::rows($query()->order($order)->limit($offset, $this->pageSize))];
    }

    /**
     * @return list<array<string, mixed>>
     */
    private static function rows(BaseQuery $query): array
    {
        /** @var list<array<string, mixed>> $rows */
        $rows = array_values($query->select()->toArray());

        return $rows;
    }
}
