<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * infra 模块的字典类型（Java infra DictTypeConstants），Excel 字典列用。
 */
final class DictTypes
{
    public const string USER_TYPE = 'user_type';
    public const string JOB_STATUS = 'infra_job_status';
    public const string JOB_LOG_STATUS = 'infra_job_log_status';
    public const string API_ERROR_LOG_PROCESS_STATUS = 'infra_api_error_log_process_status';
    public const string CONFIG_TYPE = 'infra_config_type';
    public const string BOOLEAN_STRING = 'infra_boolean_string';
    public const string OPERATE_TYPE = 'infra_operate_type';
}
