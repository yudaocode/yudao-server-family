<?php

declare(strict_types=1);

namespace app\framework\datapermission;

/**
 * Java DeptDataPermissionRespDTO：可查看全部数据、自己的数据，以及可查看的部门编号。
 */
final readonly class DeptDataPermission
{
    /**
     * @param list<int> $deptIds 去重后的部门编号
     */
    public function __construct(
        public bool $all = false,
        public bool $self = false,
        public array $deptIds = [],
    ) {}
}
