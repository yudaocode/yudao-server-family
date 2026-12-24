/**
 * 操作日志（mzt-biz-log 的 @LogRecord + yudao LogRecordServiceImpl）：业务 service 在事务提交成功后生成记录，
 * 由 system 实现的 Writer 写入 system_operate_log。
 *
 * 与 Java 的差异（与 Go 相同）：Java 在方法返回后异步写入；这里在最外层 service 提交成功后同步写入，失败只记日志。
 */
import { getLogger } from '../config/logger.js';

const logger = getLogger('operate-log');

/** 一条操作日志：类型、子类型、业务编号、操作内容、拓展字段。 */
export interface OperateLogRecord {
  readonly type: string;
  readonly subType: string;
  readonly bizId: bigint;
  readonly action: string;
  readonly extra?: string;
}

/** 操作人与请求信息（LogRecordServiceImpl#fillUserFields、fillRequestFields）。userId 为 null 时不写日志。 */
export interface OperateLogRequest {
  readonly userId: bigint | null;
  readonly userType: number;
  readonly method: string;
  readonly url: string;
  readonly userIp: string;
  readonly userAgent: string;
}

/** 写入操作日志，由 system 实现。 */
export interface OperateLogWriter {
  createOperateLog(tenantId: bigint, request: OperateLogRequest, record: OperateLogRecord): Promise<void>;
}

/**
 * 写入操作日志：没有登录用户（Java 取不到操作人时不记录）或没有记录时跳过。每条各自写入（Java 逐条异步），写入失败只记日志、丢这一条，
 * 不影响业务结果与其它各条。
 */
export async function dispatchOperateLogs(
  writer: OperateLogWriter,
  tenantId: bigint | null,
  request: OperateLogRequest,
  ...records: OperateLogRecord[]
): Promise<void> {
  if (tenantId === null || records.length === 0 || request.userId === null) {
    return;
  }
  for (const record of records) {
    try {
      await writer.createOperateLog(tenantId, request, record);
    } catch (error) {
      logger.error({ err: error, url: request.url, type: record.type, subType: record.subType }, '写入操作日志失败');
    }
  }
}

interface ScalarEntry {
  readonly property: string;
  readonly name: string;
  readonly kind: 'scalar';
  readonly old: string | null;
  readonly current: string | null;
  readonly oldShown: string;
  readonly currentShown: string;
}

interface SetEntry {
  readonly property: string;
  readonly name: string;
  readonly kind: 'set';
  readonly added: readonly string[];
  readonly removed: readonly string[];
}

/**
 * mzt-biz-log 3.0.6 的 `_DIFF` 输出：字段按属性名排序，「；」分隔；值相同不输出；旧值为 null 为「从【空】修改为」，
 * 新值为 null 为「删除了」；集合字段输出「添加了【a，b】删除了【c】」。
 */
export class OperateLogDiff {
  private readonly entries: Array<ScalarEntry | SetEntry> = [];

  scalar(property: string, name: string, old: string | null, current: string | null): this {
    return this.scalarShown(property, name, old, current, old ?? '', current ?? '');
  }

  /** 比较原值，输出另一套展示文本（如函数转换后的名称）。 */
  scalarShown(property: string, name: string, old: string | null, current: string | null, oldShown: string, currentShown: string): this {
    this.entries.push({ property, name, kind: 'scalar', old, current, oldShown, currentShown });
    return this;
  }

  set(property: string, name: string, added: readonly string[], removed: readonly string[]): this {
    this.entries.push({ property, name, kind: 'set', added, removed });
    return this;
  }

  toString(): string {
    const parts: string[] = [];
    const sorted = [...this.entries].sort((a, b) => (a.property < b.property ? -1 : a.property > b.property ? 1 : 0));
    for (const entry of sorted) {
      if (entry.kind === 'scalar') {
        if (entry.old === entry.current) {
          continue;
        }
        if (entry.old === null) {
          parts.push(`【${entry.name}】从【空】修改为【${entry.currentShown}】`);
        } else if (entry.current === null) {
          parts.push(`删除了【${entry.name}】：【${entry.oldShown}】`);
        } else {
          parts.push(`【${entry.name}】从【${entry.oldShown}】修改为【${entry.currentShown}】`);
        }
        continue;
      }
      const added = entry.added.join('，');
      const removed = entry.removed.join('，');
      if (added !== '' && removed !== '') {
        parts.push(`【${entry.name}】添加了【${added}】删除了【${removed}】`);
      } else if (added !== '') {
        parts.push(`【${entry.name}】添加了【${added}】`);
      } else if (removed !== '') {
        parts.push(`【${entry.name}】删除了【${removed}】`);
      }
    }
    return parts.join('；');
  }
}
