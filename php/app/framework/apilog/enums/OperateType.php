<?php

declare(strict_types=1);

namespace app\framework\apilog\enums;

/**
 * 操作日志的操作类型（OperateTypeEnum）。
 */
final class OperateType
{
    /** 查询。 */
    public const int GET = 1;
    /** 新增。 */
    public const int CREATE = 2;
    /** 修改。 */
    public const int UPDATE = 3;
    /** 删除。 */
    public const int DELETE = 4;
    /** 导出。 */
    public const int EXPORT = 5;
    /** 导入。 */
    public const int IMPORT = 6;
    /** 其它：无法归类时使用，操作名可以进一步标识。 */
    public const int OTHER = 0;

    /** @var array<string, int> 枚举名到取值（@ApiAccessLog(operateType) 里写的是枚举名）。 */
    public const array BY_NAME = [
        'GET' => self::GET,
        'CREATE' => self::CREATE,
        'UPDATE' => self::UPDATE,
        'DELETE' => self::DELETE,
        'EXPORT' => self::EXPORT,
        'IMPORT' => self::IMPORT,
        'OTHER' => self::OTHER,
    ];
}
