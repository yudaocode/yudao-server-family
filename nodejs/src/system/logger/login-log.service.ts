/**
 * 登录日志（LoginLogServiceImpl#createLoginLog）。立即落库：登录流程不在事务里，后续失败也保留日志，与 Java 一致。
 * trace_id 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { auditColumns, insertRow } from '../../framework/db/columns.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { Tables } from '../entity/tables.js';

/** LoginLogCreateReqDTO；operator 为本次请求的登录用户（写 creator、updater），匿名为 null。 */
export interface LoginLogCreateReq {
  logType: number;
  userId: bigint | null;
  userType: number;
  username: string;
  result: number;
  userIp: string;
  userAgent: string;
  operator: bigint | null;
}

/** 按字符（码点）截断到列宽，避免超长的账号或 User-Agent 让日志写入失败。 */
export function truncateChars(value: string, limit: number): string {
  const chars = Array.from(value);
  return chars.length <= limit ? value : chars.slice(0, limit).join('');
}

@Injectable()
export class LoginLogService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  async createLoginLog(scope: TenantScope, req: LoginLogCreateReq): Promise<void> {
    const tenantId = scope.insertId();
    const now = this.clock.format(new Date());
    await insertRow(this.dataSource.manager, Tables.LOGIN_LOG, {
      log_type: req.logType,
      trace_id: '',
      user_id: req.userId ?? 0n,
      user_type: req.userType,
      username: truncateChars(req.username, 50),
      result: req.result,
      user_ip: truncateChars(req.userIp, 50),
      user_agent: truncateChars(req.userAgent, 512),
      create_time: now,
      update_time: now,
      ...auditColumns(req.operator),
      tenant_id: tenantId,
    });
  }
}
