/** Infra 模块用到的 Java 枚举取值。 */

/** ConfigTypeEnum：参数配置的类型。 */
export const ConfigType = {
  /** 系统内置。 */
  SYSTEM: 1,
  /** 自定义。 */
  CUSTOM: 2,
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
