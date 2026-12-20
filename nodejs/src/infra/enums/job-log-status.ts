/** JobLogStatusEnum：执行日志的状态。 */
export const JobLogStatus = {
  /** 运行中。 */
  RUNNING: 0,
  /** 成功。 */
  SUCCESS: 1,
  /** 失败。 */
  FAILURE: 2,
} as const;
