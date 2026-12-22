<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\db\Db;

/**
 * infra_codegen_column 的一行（Java CodegenColumnDO，@TenantIgnore）。
 */
final readonly class CodegenColumnDO
{
    public const string TABLE = 'infra_codegen_column';

    public function __construct(
        public int $id,
        public int $tableId,
        public string $columnName,
        public string $dataType,
        public string $columnComment,
        public bool $nullable,
        public bool $primaryKey,
        public int $ordinalPosition,
        public string $javaType,
        public string $javaField,
        public ?string $dictType,
        public ?string $example,
        public bool $createOperation,
        public bool $updateOperation,
        public bool $listOperation,
        public string $listOperationCondition,
        public bool $listOperationResult,
        public string $htmlType,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (int) $row['table_id'],
            (string) $row['column_name'],
            (string) $row['data_type'],
            (string) $row['column_comment'],
            Db::bit($row['nullable']),
            Db::bit($row['primary_key']),
            (int) $row['ordinal_position'],
            (string) $row['java_type'],
            (string) $row['java_field'],
            $row['dict_type'] === null ? null : (string) $row['dict_type'],
            $row['example'] === null ? null : (string) $row['example'],
            Db::bit($row['create_operation']),
            Db::bit($row['update_operation']),
            Db::bit($row['list_operation']),
            (string) $row['list_operation_condition'],
            Db::bit($row['list_operation_result']),
            (string) $row['html_type'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * 夹具与测试用：按 CodegenColumnDO 的 JSON 属性构造（缺省的字段取空值）。
     *
     * @param array<string, mixed> $data
     */
    public static function fromArray(array $data): self
    {
        $string = static fn(string $key): string => (string) ($data[$key] ?? '');

        return new self(
            (int) ($data['id'] ?? 0),
            (int) ($data['tableId'] ?? 0),
            $string('columnName'),
            $string('dataType'),
            $string('columnComment'),
            (bool) ($data['nullable'] ?? false),
            (bool) ($data['primaryKey'] ?? false),
            (int) ($data['ordinalPosition'] ?? 0),
            $string('javaType'),
            $string('javaField'),
            isset($data['dictType']) ? (string) $data['dictType'] : null,
            isset($data['example']) ? (string) $data['example'] : null,
            (bool) ($data['createOperation'] ?? false),
            (bool) ($data['updateOperation'] ?? false),
            (bool) ($data['listOperation'] ?? false),
            $string('listOperationCondition'),
            (bool) ($data['listOperationResult'] ?? false),
            $string('htmlType'),
            null,
        );
    }

    /**
     * CodegenColumnRespVO（字段顺序同 Java；E2E 的 COLUMN_RESP_KEYS）。
     *
     * @return array{
     *     id: int, tableId: int, columnName: string, dataType: string, columnComment: string, nullable: bool,
     *     primaryKey: bool, ordinalPosition: int, javaType: string, javaField: string, dictType: ?string,
     *     example: ?string, createOperation: bool, updateOperation: bool, listOperation: bool,
     *     listOperationCondition: string, listOperationResult: bool, htmlType: string,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'tableId' => $this->tableId,
            'columnName' => $this->columnName,
            'dataType' => $this->dataType,
            'columnComment' => $this->columnComment,
            'nullable' => $this->nullable,
            'primaryKey' => $this->primaryKey,
            'ordinalPosition' => $this->ordinalPosition,
            'javaType' => $this->javaType,
            'javaField' => $this->javaField,
            'dictType' => $this->dictType,
            'example' => $this->example,
            'createOperation' => $this->createOperation,
            'updateOperation' => $this->updateOperation,
            'listOperation' => $this->listOperation,
            'listOperationCondition' => $this->listOperationCondition,
            'listOperationResult' => $this->listOperationResult,
            'htmlType' => $this->htmlType,
            'createTime' => $this->createTime,
        ];
    }
}
