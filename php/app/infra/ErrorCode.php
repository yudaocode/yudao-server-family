<?php

declare(strict_types=1);

namespace app\infra;

use app\framework\exception\ErrorCode as Code;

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
