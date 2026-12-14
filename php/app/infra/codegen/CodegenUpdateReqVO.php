<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\exception\ServiceException;
use app\framework\web\IncompleteJsonObject;
use app\framework\web\JsonBody;

final readonly class CodegenUpdateReqVO
{
    /**
     * @param list<CodegenColumnSaveReqVO> $columns
     */
    public function __construct(
        public CodegenTableSaveReqVO $table,
        public array $columns,
    ) {}

    /**
     * table、columns 是嵌套对象（@Valid @NotNull）。先按 Jackson 读完整个请求体：成员按在文档里的顺序逐个转换，嵌套对象
     * 按同样的规则，结构不匹配时报「请求参数类型错误:完整路径」（如 `columns[1].ordinalPosition`）；再按 @Valid 校验：
     * table、columns 非 null，table 的各字段与 @AssertTrue，columns 每个成员的各字段（多个违规时 Java 不保证取哪一条，
     * 这里按 table、columns 的顺序取第一条；同 Go `bindUpdate`）。
     */
    public static function fromJson(\stdClass $body): self
    {
        $table = null;
        $columns = null;
        // 请求体残缺时（IncompleteJsonObject）按同样的顺序转换出错前的成员与正在读的成员，都通过时报原来的语法错误
        $bind = static function (string $name, mixed $value) use (&$table, &$columns): void {
            if ($name === 'table') {
                $table = $value === null ? null : new CodegenTableSaveReqVO(self::bindObject($value, CodegenTableSaveReqVO::TYPES, 'table'));
            } elseif ($name === 'columns') {
                $columns = $value === null ? null : self::bindColumns($value);
            }
        };
        $incomplete = $body instanceof IncompleteJsonObject ? $body : null;
        foreach ($incomplete === null ? get_object_vars($body) : $incomplete->members() as $name => $value) {
            $bind((string) $name, $value);
        }
        if ($incomplete !== null) {
            $pending = $incomplete->pending();
            if ($pending !== null) {
                $bind(...$pending);
            }

            throw $incomplete->error();
        }
        if ($table === null) {
            throw ServiceException::invalidParam('表定义不能为空');
        }
        if ($columns === null) {
            throw ServiceException::invalidParam('字段定义不能为空');
        }
        $table->validate();
        foreach ($columns as $column) {
            $column?->validate(); // @Valid 跳过 null 成员
        }
        $result = [];
        foreach ($columns as $column) {
            if ($column === null) {
                throw new \RuntimeException('字段定义含 null 成员（BeanUtils.toBean 后 updateById(null) 抛异常）');
            }
            $result[] = $column;
        }

        return new self($table, $result);
    }

    /**
     * @return list<CodegenColumnSaveReqVO|null>
     */
    private static function bindColumns(mixed $value): array
    {
        if (!is_array($value)) {
            throw ServiceException::typeMismatch('columns');
        }
        $columns = [];
        foreach (array_values($value) as $index => $item) {
            $columns[] = $item === null
                ? null
                : new CodegenColumnSaveReqVO(self::bindObject($item, CodegenColumnSaveReqVO::TYPES, 'columns[' . $index . ']'));
        }

        return $columns;
    }

    /**
     * 按成员在文档里的顺序转换已知字段（未知成员忽略，遇到第一个错误即停），没给的字段为 null。
     *
     * @param array<string, string> $types
     * @return array<string, mixed>
     */
    private static function bindObject(mixed $value, array $types, string $path): array
    {
        if (!$value instanceof \stdClass) {
            throw ServiceException::typeMismatch($path);
        }
        $data = array_fill_keys(array_keys($types), null);
        foreach (get_object_vars($value) as $name => $item) {
            $name = (string) $name;
            if (isset($types[$name])) {
                $data[$name] = JsonBody::convert($path . '.' . $name, $types[$name], $item);
            }
        }

        return $data;
    }
}
