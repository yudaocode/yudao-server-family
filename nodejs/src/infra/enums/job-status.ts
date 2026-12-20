/** JobStatusEnum：定时任务的状态。 */
export const JobStatus = {
  /** 初始化（Java 创建过程中短暂出现）。 */
  INIT: 0,
  /** 开启。 */
  NORMAL: 1,
  /** 暂停。 */
  STOP: 2,
} as const;
