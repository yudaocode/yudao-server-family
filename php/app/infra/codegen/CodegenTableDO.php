<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\db\Db;
use app\infra\enums\CodegenFrontType;
use app\infra\enums\CodegenScene;
use app\infra\enums\CodegenTemplateType;

/**
 * infra_codegen_table 的一行（Java CodegenTableDO，@TenantIgnore，表没有 tenant_id）。
 */
final readonly class CodegenTableDO
{
    public const string TABLE = 'infra_codegen_table';

    public function __construct(
        public int $id,
        public int $dataSourceConfigId,
        public int $scene,
        public string $tableName,
        public string $tableComment,
        public ?string $remark,
        public string $moduleName,
        public string $businessName,
        public string $className,
        public string $classComment,
        public ?string $author,
        public int $templateType,
        public int $frontType,
        public ?int $parentMenuId,
        public ?int $masterTableId,
        public ?int $subJoinColumnId,
        public ?bool $subJoinMany,
        public ?int $treeParentColumnId,
        public ?int $treeNameColumnId,
        public ?\DateTimeImmutable $createTime,
        public ?\DateTimeImmutable $updateTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        $long = static fn(mixed $value): ?int => $value === null ? null : (int) $value;

        return new self(
            (int) $row['id'],
            (int) $row['data_source_config_id'],
            (int) $row['scene'],
            (string) $row['table_name'],
            (string) $row['table_comment'],
            $row['remark'] === null ? null : (string) $row['remark'],
            (string) $row['module_name'],
            (string) $row['business_name'],
            (string) $row['class_name'],
            (string) $row['class_comment'],
            $row['author'] === null ? null : (string) $row['author'],
            (int) $row['template_type'],
            (int) $row['front_type'],
            $long($row['parent_menu_id']),
            $long($row['master_table_id']),
            $long($row['sub_join_column_id']),
            $row['sub_join_many'] === null ? null : Db::bit($row['sub_join_many']),
            $long($row['tree_parent_column_id']),
            $long($row['tree_name_column_id']),
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
            Db::parseTime($row['update_time'] === null ? null : (string) $row['update_time'], $zone),
        );
    }

    /**
     * 夹具与测试用：按 CodegenTableDO 的 JSON 属性构造（缺省的字段取空值）。
     *
     * @param array<string, mixed> $data
     */
    public static function fromArray(array $data): self
    {
        $string = static fn(string $key): string => (string) ($data[$key] ?? '');
        $long = static fn(string $key): ?int => isset($data[$key]) ? (int) $data[$key] : null;

        return new self(
            (int) ($data['id'] ?? 0),
            (int) ($data['dataSourceConfigId'] ?? 0),
            (int) ($data['scene'] ?? CodegenScene::ADMIN),
            $string('tableName'),
            $string('tableComment'),
            isset($data['remark']) ? (string) $data['remark'] : null,
            $string('moduleName'),
            $string('businessName'),
            $string('className'),
            $string('classComment'),
            isset($data['author']) ? (string) $data['author'] : null,
            (int) ($data['templateType'] ?? CodegenTemplateType::ONE),
            (int) ($data['frontType'] ?? CodegenFrontType::VUE3_ELEMENT_PLUS),
            $long('parentMenuId'),
            $long('masterTableId'),
            $long('subJoinColumnId'),
            isset($data['subJoinMany']) ? (bool) $data['subJoinMany'] : null,
            $long('treeParentColumnId'),
            $long('treeNameColumnId'),
            null,
            null,
        );
    }

    public function isMasterTemplate(): bool
    {
        return in_array($this->templateType, [CodegenTemplateType::MASTER_NORMAL, CodegenTemplateType::MASTER_ERP, CodegenTemplateType::MASTER_INNER], true);
    }

    /**
     * CodegenTableRespVO（字段顺序同 Java：先 CodegenTableBaseVO，再 id 等；E2E 的 TABLE_KEYS）。
     *
     * @return array{
     *     id: int, scene: int, tableName: string, tableComment: string, remark: ?string, moduleName: string,
     *     businessName: string, className: string, classComment: string, author: ?string, templateType: int,
     *     frontType: int, parentMenuId: ?int, masterTableId: ?int, subJoinColumnId: ?int, subJoinMany: ?bool,
     *     treeParentColumnId: ?int, treeNameColumnId: ?int, dataSourceConfigId: int, createTime: ?\DateTimeImmutable,
     *     updateTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'scene' => $this->scene,
            'tableName' => $this->tableName,
            'tableComment' => $this->tableComment,
            'remark' => $this->remark,
            'moduleName' => $this->moduleName,
            'businessName' => $this->businessName,
            'className' => $this->className,
            'classComment' => $this->classComment,
            'author' => $this->author,
            'templateType' => $this->templateType,
            'frontType' => $this->frontType,
            'parentMenuId' => $this->parentMenuId,
            'masterTableId' => $this->masterTableId,
            'subJoinColumnId' => $this->subJoinColumnId,
            'subJoinMany' => $this->subJoinMany,
            'treeParentColumnId' => $this->treeParentColumnId,
            'treeNameColumnId' => $this->treeNameColumnId,
            'dataSourceConfigId' => $this->dataSourceConfigId,
            'createTime' => $this->createTime,
            'updateTime' => $this->updateTime,
        ];
    }
}
