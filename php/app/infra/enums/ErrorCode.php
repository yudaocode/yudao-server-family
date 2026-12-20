<?php

declare(strict_types=1);

namespace app\infra\enums;

use app\framework\common\exception\ErrorCode as Code;

/**
 * Infra 模块错误码，数值和文案与 Java infra ErrorCodeConstants 一致，只列出已用到的项。
 */
final class ErrorCode
{
    public static function configNotExists(): Code
    {
        return new Code(1_001_000_001, '参数配置不存在');
    }

    public static function configKeyDuplicate(): Code
    {
        return new Code(1_001_000_002, '参数配置 key 重复');
    }

    public static function configCanNotDeleteSystemType(): Code
    {
        return new Code(1_001_000_003, '不能删除类型为系统内置的参数配置');
    }

    public static function configGetValueErrorIfVisible(): Code
    {
        return new Code(1_001_000_004, '获取参数配置失败，原因：不允许获取不可见配置');
    }

    public static function jobNotExists(): Code
    {
        return new Code(1_001_001_000, '定时任务不存在');
    }

    public static function jobHandlerExists(): Code
    {
        return new Code(1_001_001_001, '定时任务的处理器已经存在');
    }

    public static function jobChangeStatusInvalid(): Code
    {
        return new Code(1_001_001_002, '只允许修改为开启或者关闭状态');
    }

    public static function jobChangeStatusEquals(): Code
    {
        return new Code(1_001_001_003, '定时任务已经处于该状态，无需修改');
    }

    public static function jobUpdateOnlyNormalStatus(): Code
    {
        return new Code(1_001_001_004, '只有开启状态的任务，才可以修改');
    }

    public static function jobCronExpressionValid(): Code
    {
        return new Code(1_001_001_005, 'CRON 表达式不正确');
    }

    public static function jobHandlerBeanNotExists(): Code
    {
        return new Code(1_001_001_006, '定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写');
    }

    public static function apiErrorLogNotFound(): Code
    {
        return new Code(1_001_002_000, 'API 错误日志不存在');
    }

    public static function apiErrorLogProcessed(): Code
    {
        return new Code(1_001_002_001, 'API 错误日志已处理');
    }

    public static function fileNotExists(): Code
    {
        return new Code(1_001_003_001, '文件不存在');
    }

    public static function fileIsEmpty(): Code
    {
        return new Code(1_001_003_002, '文件为空');
    }

    public static function filePathInvalid(): Code
    {
        return new Code(1_001_003_003, '文件路径不正确');
    }

    public static function fileTypeNotAllowed(): Code
    {
        return new Code(1_001_003_004, '不支持的文件类型');
    }

    public static function codegenTableExists(): Code
    {
        return new Code(1_001_004_002, '表定义已经存在');
    }

    public static function codegenImportTableNull(): Code
    {
        return new Code(1_001_004_001, '导入的表不存在');
    }

    public static function codegenImportColumnsNull(): Code
    {
        return new Code(1_001_004_002, '导入的字段不存在');
    }

    public static function codegenTableNotExists(): Code
    {
        return new Code(1_001_004_004, '表定义不存在');
    }

    public static function codegenColumnNotExists(): Code
    {
        return new Code(1_001_004_005, '字段义不存在');
    }

    public static function codegenSyncNoneChange(): Code
    {
        return new Code(1_001_004_007, '同步失败，不存在改变');
    }

    public static function codegenTableInfoTableCommentIsNull(): Code
    {
        return new Code(1_001_004_008, '数据库的表注释未填写');
    }

    public static function codegenTableInfoColumnCommentIsNull(): Code
    {
        return new Code(1_001_004_009, '数据库的表字段({})注释未填写');
    }

    public static function codegenMasterTableNotExists(): Code
    {
        return new Code(1_001_004_010, '主表(id={})定义不存在，请检查');
    }

    public static function codegenSubColumnNotExists(): Code
    {
        return new Code(1_001_004_011, '子表的字段(id={})不存在，请检查');
    }

    public static function codegenMasterGenerationFailNoSubTable(): Code
    {
        return new Code(1_001_004_012, '主表生成代码失败，原因：它没有子表');
    }

    public static function codegenMasterTableNameDuplicate(): Code
    {
        return new Code(1_001_004_013, '主子表规范化类名({})重复，请调整主表或子表类名');
    }

    public static function codegenMasterTableFieldDuplicate(): Code
    {
        return new Code(1_001_004_014, '主子表属性名({})重复，请调整主表字段、子表类名或关联关系');
    }

    public static function fileConfigNotExists(): Code
    {
        return new Code(1_001_006_000, '文件配置不存在');
    }

    public static function fileConfigDeleteFailMaster(): Code
    {
        return new Code(1_001_006_001, '该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件');
    }

    public static function dataSourceConfigNotExists(): Code
    {
        return new Code(1_001_007_000, '数据源配置不存在');
    }

    public static function dataSourceConfigNotOk(): Code
    {
        return new Code(1_001_007_001, '数据源配置不正确，无法进行连接');
    }
}
