<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\infra\codegen\meta\CodegenNaming;
use app\infra\codegen\meta\DbField;
use app\infra\codegen\meta\DbTableInfo;
use app\infra\enums\CodegenTemplateType;

/**
 * 表、字段定义的默认值，对应 Java CodegenBuilder（同 Go `infra/codegen/builder.go`）。结果是待插入的行（列名 → 值）。
 */
final class CodegenBuilder
{
    /** CodegenBuilder.BASE_DO_FIELDS：BaseDO 与租户的字段。 */
    public const array BASE_DO_FIELDS = ['createTime', 'updateTime', 'creator', 'updater', 'deleted', 'tenantId'];

    /** CodegenBuilder.COLUMN_HTML_TYPE_MAPPINGS：按属性名后缀（忽略大小写，后缀互不重叠）。 */
    private const array HTML_TYPE_MAPPINGS = [
        'status' => 'radio', 'sex' => 'radio', 'type' => 'select', 'image' => 'imageUpload', 'file' => 'fileUpload',
        'content' => 'editor', 'description' => 'editor', 'demo' => 'editor', 'time' => 'datetime', 'date' => 'datetime',
    ];

    /**
     * CodegenBuilder#buildTable + initTableDefault：以 system_dict_type 为例，模块 system、业务 dicttype、类名
     * DictType；类描述去掉英文引号与末尾的「表」。
     *
     * @return array<string, mixed>
     */
    public static function buildTable(DbTableInfo $table): array
    {
        $name = mb_strtolower($table->name, 'UTF-8');
        $after = CodegenNaming::subAfter($name, '_');

        return [
            'table_name' => $table->name,
            'table_comment' => $table->comment,
            'module_name' => CodegenNaming::subBefore($name, '_'),
            'business_name' => mb_strtolower(CodegenNaming::toCamelCase($after), 'UTF-8'),
            'class_name' => CodegenNaming::upperFirst(CodegenNaming::toCamelCase($after)),
            'class_comment' => CodegenNaming::removeSuffixIgnoreCase(CodegenNaming::sanitizeComment($table->comment), '表'),
            'template_type' => CodegenTemplateType::ONE,
        ];
    }

    /**
     * CodegenBuilder#buildColumns：排序从 1 开始，Byte 改为 Integer，dictType 从不推导（取列默认值 ''）。
     *
     * CREATE_EXCLUDE = {id} ∪ BASE；UPDATE_EXCLUDE = BASE；LIST_EXCLUDE = {id} ∪ BASE − {createTime}；
     * LIST_RESULT_EXCLUDE = BASE − {createTime}。
     *
     * @param list<DbField> $fields
     * @return list<array<string, mixed>>
     */
    public static function buildColumns(int $tableId, array $fields): array
    {
        $columns = [];
        foreach ($fields as $index => $field) {
            $javaType = $field->javaType === 'Byte' ? 'Integer' : $field->javaType;
            $javaField = $field->propertyName;
            $primaryKey = $field->keyFlag;
            $inBase = in_array($javaField, self::BASE_DO_FIELDS, true);
            $inListExclude = $javaField === 'id' || ($inBase && $javaField !== 'createTime');
            $condition = match (true) {
                CodegenNaming::endsWithIgnoreCase($javaField, 'name') => 'LIKE',
                CodegenNaming::endsWithIgnoreCase($javaField, 'time'), CodegenNaming::endsWithIgnoreCase($javaField, 'date') => 'BETWEEN',
                default => '=',
            };
            $columns[] = [
                'table_id' => $tableId,
                'column_name' => $field->name,
                'data_type' => $field->jdbcType,
                'column_comment' => CodegenNaming::sanitizeComment($field->comment),
                'nullable' => $field->nullable,
                'primary_key' => $primaryKey,
                'ordinal_position' => $index + 1,
                'java_type' => $javaType,
                'java_field' => $javaField,
                'example' => self::example($javaField, $field->name),
                'create_operation' => !($javaField === 'id' || $inBase) && !$primaryKey,
                'update_operation' => !$inBase || $primaryKey,
                'list_operation' => !$inListExclude && !$primaryKey,
                'list_operation_condition' => $condition,
                'list_operation_result' => !($inBase && $javaField !== 'createTime'),
                'html_type' => self::htmlTypeOf($javaField, $javaType),
            ];
        }

        return $columns;
    }

    /**
     * CodegenBuilder#processColumnUI：先按属性名后缀，Boolean 改为 radio，LocalDateTime 改为 datetime，兜底 input。
     */
    public static function htmlTypeOf(string $javaField, string $javaType): string
    {
        if ($javaType === 'Boolean') {
            return 'radio';
        }
        if ($javaType === 'LocalDateTime') {
            return 'datetime';
        }
        foreach (self::HTML_TYPE_MAPPINGS as $suffix => $htmlType) {
            if (CodegenNaming::endsWithIgnoreCase($javaField, $suffix)) {
                return $htmlType;
            }
        }

        return 'input';
    }

    /**
     * CodegenBuilder#processColumnExample：按属性名、列名后缀给出随机示例值，都不满足时为 null。
     */
    public static function example(string $javaField, string $columnName): ?string
    {
        $endsWith = static function (string $text, string ...$suffixes): bool {
            foreach ($suffixes as $suffix) {
                if (CodegenNaming::endsWithIgnoreCase($text, $suffix)) {
                    return true;
                }
            }

            return false;
        };
        $pick = static fn(string ...$values): string => $values[random_int(0, count($values) - 1)];

        return match (true) {
            // hutool randomInt(1, Short.MAX_VALUE)：[1, 32767)
            $endsWith($javaField, 'id', 'price', 'count') => (string) random_int(1, 32766),
            $endsWith($javaField, 'name') => $pick('张三', '李四', '王五', '赵六', '芋艿'),
            $endsWith($javaField, 'status', 'type') => $pick('1', '2'),
            $endsWith($columnName, 'url') => 'https://www.iocoder.cn',
            $endsWith($columnName, 'reason') => $pick('不喜欢', '不对', '不好', '不香'),
            $endsWith($columnName, 'description', 'memo', 'remark') => $pick('你猜', '随便', '你说的对'),
            default => null,
        };
    }
}
