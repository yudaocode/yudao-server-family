import type { ApiAccessLog, ApiErrorLog } from './api-log.repository.js';

/** ApiAccessLogRespVO（字段顺序同 Java）。 */
export interface ApiAccessLogRespVO {
  id: bigint;
  traceId: string;
  userId: bigint;
  userType: number;
  applicationName: string;
  requestMethod: string;
  requestUrl: string;
  requestParams: string | null;
  responseBody: string | null;
  userIp: string;
  userAgent: string;
  operateModule: string | null;
  operateName: string | null;
  operateType: number | null;
  beginTime: Date;
  endTime: Date;
  duration: number;
  resultCode: number;
  resultMsg: string | null;
  createTime: Date;
}

export function apiAccessLogResp(row: ApiAccessLog): ApiAccessLogRespVO {
  return {
    id: row.id,
    traceId: row.traceId,
    userId: row.userId,
    userType: row.userType,
    applicationName: row.applicationName,
    requestMethod: row.requestMethod,
    requestUrl: row.requestUrl,
    requestParams: row.requestParams,
    responseBody: row.responseBody,
    userIp: row.userIp,
    userAgent: row.userAgent,
    operateModule: row.operateModule,
    operateName: row.operateName,
    operateType: row.operateType,
    beginTime: row.beginTime,
    endTime: row.endTime,
    duration: row.duration,
    resultCode: row.resultCode,
    resultMsg: row.resultMsg,
    createTime: row.createTime,
  };
}

/** ApiErrorLogRespVO（字段顺序同 Java；processUserId 在 Java VO 里是 Integer）。 */
export interface ApiErrorLogRespVO {
  id: bigint;
  traceId: string;
  userId: bigint;
  userType: number;
  applicationName: string;
  requestMethod: string;
  requestUrl: string;
  requestParams: string;
  userIp: string;
  userAgent: string;
  exceptionTime: Date;
  exceptionName: string;
  exceptionMessage: string;
  exceptionRootCauseMessage: string;
  exceptionStackTrace: string;
  exceptionClassName: string;
  exceptionFileName: string;
  exceptionMethodName: string;
  exceptionLineNumber: number;
  processStatus: number;
  processTime: Date | null;
  processUserId: bigint | null;
  createTime: Date;
}

export function apiErrorLogResp(row: ApiErrorLog): ApiErrorLogRespVO {
  return {
    id: row.id,
    traceId: row.traceId,
    userId: row.userId,
    userType: row.userType,
    applicationName: row.applicationName,
    requestMethod: row.requestMethod,
    requestUrl: row.requestUrl,
    requestParams: row.requestParams,
    userIp: row.userIp,
    userAgent: row.userAgent,
    exceptionTime: row.exceptionTime,
    exceptionName: row.exceptionName,
    exceptionMessage: row.exceptionMessage,
    exceptionRootCauseMessage: row.exceptionRootCauseMessage,
    exceptionStackTrace: row.exceptionStackTrace,
    exceptionClassName: row.exceptionClassName,
    exceptionFileName: row.exceptionFileName,
    exceptionMethodName: row.exceptionMethodName,
    exceptionLineNumber: row.exceptionLineNumber,
    processStatus: row.processStatus,
    processTime: row.processTime,
    processUserId: row.processUserId,
    createTime: row.createTime,
  };
}
