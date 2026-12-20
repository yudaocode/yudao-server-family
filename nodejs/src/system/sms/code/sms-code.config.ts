/**
 * 短信验证码的配置（yudao.sms-code.*，SmsCodeProperties）。不依赖 Nest 与数据库，启动配置也用它校验验证码范围。
 */

/** yudao.sms-code.*（SmsCodeProperties）。时长为毫秒。 */
export interface SmsCodeConfig {
  readonly expireTimesMs: number;
  readonly sendFrequencyMs: number;
  readonly sendMaximumPerDay: number;
  readonly sendMaximumPerIpPerDay: number;
  readonly sendMaximumPerIpPerHour: number;
  readonly validateMaximumQuantity: number;
  readonly beginCode: number;
  readonly endCode: number;
  /**
   * 签发锁的 GET_LOCK 与 RELEASE_ALL_LOCKS 各自的时限（Node 增加的，Java 没有命名锁，不对应配置项与环境变量）：到期废弃持锁连接，
   * 取锁按系统异常失败，释放则继续发送已写入的验证码。须小于 Redis 签发锁的 10 秒租期。
   */
  readonly lockStatementTimeoutMs: number;
}

/** 验证码上限：system_sms_code.code 在 MySQL 与 PostgreSQL 都是 varchar(6)。 */
export const MAX_END_CODE = 999_999;

/**
 * Java application.yaml 与 SmsCodeProperties 的默认值；验证码范围为 6 位随机数（Java 的 application.yaml 为方便测试固定成
 * 9999，见 nodejs/AGENTS.md「短信」）。
 */
export function defaultSmsCodeConfig(beginCode = 100_000, endCode = MAX_END_CODE): SmsCodeConfig {
  return {
    expireTimesMs: 10 * 60_000,
    sendFrequencyMs: 60_000,
    sendMaximumPerDay: 10,
    sendMaximumPerIpPerDay: 20,
    sendMaximumPerIpPerHour: 10,
    validateMaximumQuantity: 5,
    beginCode,
    endCode,
    lockStatementTimeoutMs: 5_000,
  };
}

/**
 * 验证码范围能否生成并写入：0 ≤ beginCode ≤ endCode ≤ 999999（Java 不校验，begin 大于 end 时发送报
 * IllegalArgumentException，超过 6 位时写库失败）。不合法时返回原因。
 */
export function validateSmsCodeRange(beginCode: number, endCode: number): string | null {
  if (beginCode < 0 || endCode < 0) {
    return '验证码范围不能为负数';
  }
  if (beginCode > endCode) {
    return '验证码范围的起始值不能大于结束值';
  }
  if (endCode > MAX_END_CODE) {
    return `验证码范围的结束值不能超过 ${MAX_END_CODE}（验证码列宽 6）`;
  }
  return null;
}

export const SMS_CODE_CONFIG = Symbol('SMS_CODE_CONFIG');
