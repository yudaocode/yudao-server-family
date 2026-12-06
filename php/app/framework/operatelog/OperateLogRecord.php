<?php

declare(strict_types=1);

namespace app\framework\operatelog;

/**
 * 一条待写入的操作日志中由 `@LogRecord` 决定的部分（type、subType、bizNo、success 模板渲染后的 action、extra）。
 */
final readonly class OperateLogRecord
{
    public function __construct(
        public string $type,
        public string $subType,
        public int $bizId,
        public string $action,
        public string $extra = '',
    ) {}
}
