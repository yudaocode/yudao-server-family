/** SmsTemplateAuditStatusEnum：短信模板在渠道侧的审核状态。 */
export const SmsTemplateAuditStatus = {
  /** 审核中。 */
  CHECKING: 1,
  /** 审核通过。 */
  SUCCESS: 2,
  /** 审核不通过。 */
  FAIL: 3,
} as const;
