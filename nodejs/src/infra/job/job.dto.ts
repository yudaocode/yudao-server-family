import { Field, notEmpty, notNull } from '../../framework/web/binding/dto.js';
import type { Job, JobLog } from './job.repository.js';

export class JobSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notEmpty('任务名称不能为空'))
  name!: string | null;

  @Field('string', notEmpty('处理器的名字不能为空'))
  handlerName!: string | null;

  @Field('string')
  handlerParam!: string | null;

  @Field('string', notEmpty('CRON 表达式不能为空'))
  cronExpression!: string | null;

  @Field('integer', notNull('重试次数不能为空'))
  retryCount!: number | null;

  @Field('integer', notNull('重试间隔不能为空'))
  retryInterval!: number | null;

  @Field('integer')
  monitorTimeout!: number | null;
}

export interface JobRespVO {
  id: bigint;
  name: string;
  status: number;
  handlerName: string;
  handlerParam: string | null;
  cronExpression: string;
  retryCount: number;
  retryInterval: number;
  monitorTimeout: number;
  createTime: Date;
}

export function jobResp(row: Job): JobRespVO {
  return {
    id: row.id,
    name: row.name,
    status: row.status,
    handlerName: row.handlerName,
    handlerParam: row.handlerParam,
    cronExpression: row.cronExpression,
    retryCount: row.retryCount,
    retryInterval: row.retryInterval,
    monitorTimeout: row.monitorTimeout,
    createTime: row.createTime,
  };
}

export interface JobLogRespVO {
  id: bigint;
  jobId: bigint;
  handlerName: string;
  handlerParam: string | null;
  executeIndex: number;
  beginTime: Date;
  endTime: Date | null;
  duration: number | null;
  status: number;
  result: string | null;
  createTime: Date;
}

export function jobLogResp(row: JobLog): JobLogRespVO {
  return {
    id: row.id,
    jobId: row.jobId,
    handlerName: row.handlerName,
    handlerParam: row.handlerParam,
    executeIndex: row.executeIndex,
    beginTime: row.beginTime,
    endTime: row.endTime,
    duration: row.duration,
    status: row.status,
    result: row.result,
    createTime: row.createTime,
  };
}
