/**
 * API 访问日志与 API 错误日志（ApiAccessLogServiceImpl、ApiErrorLogServiceImpl），同时实现 framework/apilog 的写入接口。
 *
 * 写入时的租户由 web 层按 Java 的租户上下文算好（请求有租户编号时为该租户，与路由是否忽略租户无关；没有时为 0）。
 * request_params、result_msg 的截断与其它列的有界值已在入队前完成（framework/apilog/dispatcher.ts），这里原样写入；
 * 超出列宽时写库失败、这条丢失（与 Java 一致）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import type { AccessLog, ApiLogWriter, ErrorLog } from '../../framework/apilog/dispatcher.js';
import { auditColumns, insertAudit, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ApiErrorLogProcessStatus } from '../enums/index.js';
import { ErrorCodes } from '../enums/error-code.js';
import {
  type ApiAccessLog,
  type ApiAccessLogPageQuery,
  type ApiErrorLog,
  type ApiErrorLogPageQuery,
  ApiLogRepository,
} from './api-log.repository.js';

@Injectable()
export class ApiLogService implements ApiLogWriter {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ApiLogRepository) private readonly repository: ApiLogRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /**
   * ApiAccessLogServiceImpl#createApiAccessLog：creator、updater 不写（Java 在 Spring Security 外层提交，登录用户已清空）；
   * 没有处理器信息时 operate_module、operate_name 为 NULL，operate_type 取列默认值；requestEnable = false 时不写 request_params。
   */
  async createAccessLog(log: AccessLog): Promise<void> {
    const values: Record<string, unknown> = {
      trace_id: log.traceId,
      user_id: log.userId,
      user_type: log.userType,
      application_name: log.applicationName,
      request_method: log.requestMethod,
      request_url: log.requestUrl,
      user_ip: log.userIp,
      user_agent: log.userAgent,
      begin_time: this.clock.format(log.beginTime),
      end_time: this.clock.format(log.endTime),
      duration: log.duration,
      result_code: log.resultCode,
      result_msg: log.resultMsg,
      tenant_id: log.tenantId,
      ...insertAudit(this.clock.format(new Date()), null),
    };
    if (log.requestParams !== null) {
      values.request_params = log.requestParams;
    }
    if (log.operateModule !== null) {
      values.operate_module = log.operateModule;
    }
    if (log.operateName !== null) {
      values.operate_name = log.operateName;
    }
    if (log.operateType !== null) {
      values.operate_type = log.operateType;
    }
    await this.repository.insertAccessLog(this.manager, values);
  }

  /** ApiErrorLogServiceImpl#createApiErrorLog：处理状态为未处理；creator、updater 为发生异常时的登录用户。 */
  async createErrorLog(log: ErrorLog): Promise<void> {
    await this.repository.insertErrorLog(this.manager, {
      trace_id: log.traceId,
      user_id: log.userId,
      user_type: log.userType,
      application_name: log.applicationName,
      request_method: log.requestMethod,
      request_url: log.requestUrl,
      request_params: log.requestParams,
      user_ip: log.userIp,
      user_agent: log.userAgent,
      exception_time: this.clock.format(log.exceptionTime),
      exception_name: log.exceptionName,
      exception_message: log.exceptionMessage,
      exception_root_cause_message: log.exceptionRootCauseMessage,
      exception_stack_trace: log.exceptionStackTrace,
      exception_class_name: log.exceptionClassName,
      exception_file_name: log.exceptionFileName,
      exception_method_name: log.exceptionMethodName,
      exception_line_number: log.exceptionLineNumber,
      process_status: ApiErrorLogProcessStatus.INIT,
      tenant_id: log.tenantId,
      ...insertAudit(this.clock.format(new Date()), null),
      ...auditColumns(log.operator),
    });
  }

  /** ApiAccessLogServiceImpl#getApiAccessLogPage。 */
  getAccessLogPage(ts: TenantScope, req: ApiAccessLogPageQuery): Promise<PageResult<ApiAccessLog>> {
    return this.repository.selectAccessLogPage(this.manager, this.clock, ts, req);
  }

  /** ApiAccessLogServiceImpl#getApiAccessLog：不存在时为 null。 */
  getAccessLog(ts: TenantScope, id: bigint): Promise<ApiAccessLog | null> {
    return this.repository.selectAccessLogById(this.manager, this.clock, ts, id);
  }

  /** ApiErrorLogServiceImpl#getApiErrorLogPage。 */
  getErrorLogPage(ts: TenantScope, req: ApiErrorLogPageQuery): Promise<PageResult<ApiErrorLog>> {
    return this.repository.selectErrorLogPage(this.manager, this.clock, ts, req);
  }

  /** ApiErrorLogServiceImpl#getApiErrorLog：不存在时为 null。 */
  getErrorLog(ts: TenantScope, id: bigint): Promise<ApiErrorLog | null> {
    return this.repository.selectErrorLogById(this.manager, this.clock, ts, id);
  }

  /**
   * ApiErrorLogServiceImpl#updateApiErrorLogProcess：只有未处理的日志能标记；处理状态的取值不校验。与 Java 一样先查再按编号
   * 更新，不加锁。
   */
  async updateErrorLogProcess(ts: TenantScope, id: bigint, processStatus: number, operator: bigint | null): Promise<void> {
    const found = await this.getErrorLog(ts, id);
    if (found === null) {
      throw exception(ErrorCodes.API_ERROR_LOG_NOT_FOUND);
    }
    if (found.processStatus !== ApiErrorLogProcessStatus.INIT) {
      throw exception(ErrorCodes.API_ERROR_LOG_PROCESSED);
    }
    const now = new Date();
    const values: Record<string, unknown> = {
      process_status: processStatus,
      process_time: this.clock.format(now),
      ...updateAudit(this.clock.format(now), operator),
    };
    if (operator !== null) {
      values.process_user_id = operator;
    }
    await this.repository.updateErrorLogById(this.manager, ts, id, values);
  }
}
