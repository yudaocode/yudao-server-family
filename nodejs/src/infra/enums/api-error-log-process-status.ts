/** ApiErrorLogProcessStatusEnum：API 错误日志的处理状态。 */
export const ApiErrorLogProcessStatus = {
  /** 未处理。 */
  INIT: 0,
  /** 已处理。 */
  DONE: 1,
  /** 已忽略。 */
  IGNORE: 2,
} as const;
