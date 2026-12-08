/** Infra 模块用到的 Java 枚举取值。 */

/** ConfigTypeEnum：参数配置的类型。 */
export const ConfigType = {
  /** 系统内置。 */
  SYSTEM: 1,
  /** 自定义。 */
  CUSTOM: 2,
} as const;

/** JobStatusEnum：定时任务的状态。 */
export const JobStatus = {
  /** 初始化（Java 创建过程中短暂出现）。 */
  INIT: 0,
  /** 开启。 */
  NORMAL: 1,
  /** 暂停。 */
  STOP: 2,
} as const;

/** FileStorageEnum：文件存储器。 */
export const FileStorage = {
  DB: 1,
  LOCAL: 10,
  FTP: 11,
  SFTP: 12,
  S3: 20,
} as const;

/** JobLogStatusEnum：执行日志的状态。 */
export const JobLogStatus = {
  RUNNING: 0,
  SUCCESS: 1,
  FAILURE: 2,
} as const;

/** ApiErrorLogProcessStatusEnum：API 错误日志的处理状态。 */
export const ApiErrorLogProcessStatus = {
  /** 未处理。 */
  INIT: 0,
  /** 已处理。 */
  DONE: 1,
  /** 已忽略。 */
  IGNORE: 2,
} as const;
