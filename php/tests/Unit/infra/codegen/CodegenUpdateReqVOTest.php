<?php

declare(strict_types=1);

namespace tests\Unit\infra\codegen;

use app\framework\common\exception\ServiceException;
use app\framework\web\json\JsonBody;
use app\infra\codegen\CodegenCreateListReqVO;
use app\infra\codegen\CodegenUpdateReqVO;
use PHPUnit\Framework\TestCase;

/**
 * CodegenUpdateReqVO 的嵌套解析与校验（同 Go `bindUpdate`；文案与 e2e/go/test_infra_codegen.py 的 test_update 一致）。
 */
final class CodegenUpdateReqVOTest extends TestCase
{
    private const array TABLE = [
        'id' => 1, 'scene' => 1, 'tableName' => 't', 'tableComment' => 'c', 'moduleName' => 'infra', 'businessName' => 'demo',
        'className' => 'Demo', 'classComment' => 'c', 'author' => 'a', 'templateType' => 1, 'frontType' => 20, 'parentMenuId' => 1,
        'createTime' => 1765000000000, 'isParentMenuIdValid' => true,
    ];

    private const array COLUMN = [
        'id' => 2, 'tableId' => 1, 'columnName' => 'id', 'dataType' => 'BIGINT', 'columnComment' => '编号', 'nullable' => false,
        'primaryKey' => true, 'ordinalPosition' => 1, 'javaType' => 'Long', 'javaField' => 'id', 'dictType' => '', 'example' => null,
        'createOperation' => false, 'updateOperation' => 'true', 'listOperation' => false, 'listOperationCondition' => '=',
        'listOperationResult' => true, 'htmlType' => 'input', 'extraField' => '忽略',
    ];

    /**
     * @param array<string, mixed> $body
     */
    private static function bind(array $body): CodegenUpdateReqVO
    {
        return CodegenUpdateReqVO::fromJson(JsonBody::decode('application/json', json_encode($body, JSON_THROW_ON_ERROR)));
    }

    /**
     * @param array<string, mixed> $body
     */
    private static function error(array $body): string
    {
        try {
            self::bind($body);
        } catch (ServiceException $e) {
            return $e->errorCode . ' ' . $e->errorMsg;
        }

        return 'ok';
    }

    public function testBind(): void
    {
        $req = self::bind(['table' => self::TABLE + ['remark' => null, 'subJoinMany' => 'true'], 'columns' => [self::COLUMN]]);
        self::assertSame(1, $req->table->long('id'));
        $values = $req->table->values();
        self::assertSame([1, 'Demo', 1], [$values['scene'], $values['class_name'], $values['sub_join_many']]);
        self::assertArrayNotHasKey('remark', $values);
        self::assertArrayNotHasKey('data_source_config_id', $values);
        $first = $req->columns[0];
        self::assertNotNull($first);
        self::assertSame(2, $first->id());
        $column = $first->values();
        self::assertSame([1, 0, 1], [$column['update_operation'], $column['nullable'], $column['ordinal_position']]);
        self::assertArrayNotHasKey('example', $column);
    }

    public function testErrors(): void
    {
        $invalid = static fn(string $message): string => '400 请求参数不正确:' . $message;
        self::assertSame(
            $invalid('上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段'),
            self::error(['table' => ['parentMenuId' => null] + self::TABLE, 'columns' => []]),
        );
        self::assertSame('ok', self::error(['table' => ['scene' => 2, 'parentMenuId' => null] + self::TABLE, 'columns' => []]));
        self::assertSame($invalid('模块名只能由小写字母和数字组成，且不能以数字开头'), self::error(['table' => ['moduleName' => 'Bad'] + self::TABLE, 'columns' => []]));
        self::assertSame($invalid('类名称必须以大写字母开头，且只能由字母和数字组成'), self::error(['table' => ['className' => 'bad'] + self::TABLE, 'columns' => []]));
        self::assertSame($invalid('显示类型不能为空'), self::error(['table' => self::TABLE, 'columns' => [['htmlType' => null] + self::COLUMN]]));
        self::assertSame($invalid('表定义不能为空'), self::error(['columns' => []]));
        self::assertSame($invalid('字段定义不能为空'), self::error(['table' => self::TABLE]));
        self::assertSame('400 请求参数类型错误:abc', self::error(['table' => self::TABLE, 'columns' => [['nullable' => 'abc'] + self::COLUMN]]));
        self::assertSame(
            '400 请求参数类型错误:columns[1].ordinalPosition',
            self::error(['table' => self::TABLE, 'columns' => [self::COLUMN, ['ordinalPosition' => ['x' => 1]] + self::COLUMN]]),
        );
        self::assertSame('400 请求参数类型错误:table', self::error(['table' => 'abc', 'columns' => []]));
        self::assertSame('400 请求参数类型错误:columns', self::error(['table' => self::TABLE, 'columns' => 'abc']));
        // 成员按文档顺序转换：先遇到 columns 的错误
        self::assertSame('400 请求参数类型错误:columns', self::error(['columns' => 'abc', 'table' => 'abc']));
        // null 成员跳过校验、原样保留（CodegenService 更新时滤掉，子表校验时按位置 NPE）
        self::assertSame([null], self::bind(['table' => self::TABLE, 'columns' => [null]])->columns);
    }

    public function testCreateList(): void
    {
        $req = CodegenCreateListReqVO::fromJson(JsonBody::decode('application/json', '{"dataSourceConfigId":"0","tableNames":["a",null]}'));
        self::assertSame([0, ['a', null]], [$req->dataSourceConfigId, $req->tableNames]);
        foreach (['{"tableNames":[]}' => '数据源配置的编号不能为空', '{"dataSourceConfigId":0}' => '表名数组不能为空'] as $body => $message) {
            try {
                CodegenCreateListReqVO::fromJson(JsonBody::decode('application/json', $body));
                self::fail($body);
            } catch (ServiceException $e) {
                self::assertSame('请求参数不正确:' . $message, $e->errorMsg);
            }
        }
    }
}
