<?php

declare(strict_types=1);

namespace app\framework\datapermission;

/**
 * Java DeptDataPermissionRespDTO：可查看全部数据、自己的数据，以及可查看的部门编号。
 */
final readonly class DeptDataPermission
{
    /**
     * @param list<int|null> $deptIds 去重后的部门编号；角色的 data_scope_dept_ids 含 null 成员（历史数据）时带 null
     */
    public function __construct(
        public bool $all = false,
        public bool $self = false,
        public array $deptIds = [],
    ) {}
}
