/** Java `DictTypeConstants`（infra 模块）里 Excel 字典列（`@DictFormat`）用到的字典类型。 */
export const InfraExcelDictTypes = {
  USER_TYPE: 'user_type',
  JOB_STATUS: 'infra_job_status',
  JOB_LOG_STATUS: 'infra_job_log_status',
  API_ERROR_LOG_PROCESS_STATUS: 'infra_api_error_log_process_status',
  CONFIG_TYPE: 'infra_config_type',
  BOOLEAN_STRING: 'infra_boolean_string',
  OPERATE_TYPE: 'infra_operate_type',
} as const;
