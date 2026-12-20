import { Field, notNull } from '../../framework/web/binding/dto.js';
import type { FileConfigWithClient } from './file-config.service.js';
import type { FileRow } from './file.repository.js';

export class FileConfigSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('配置名不能为空'))
  name!: string | null;

  @Field('integer', notNull('存储器不能为空'))
  storage!: number | null;

  /** Map<String, Object>：按 Jackson 另读一遍（framework/web/binding/map-body.ts），这里只校验非 null。 */
  @Field('any', notNull('存储配置不能为空'))
  config!: unknown;

  @Field('string')
  remark!: string | null;
}

export interface FileConfigRespVO {
  id: bigint;
  name: string;
  storage: number;
  master: boolean;
  config: Record<string, string | number | boolean | null> | null;
  remark: string | null;
  createTime: Date;
}

export function fileConfigResp({ row, config }: FileConfigWithClient): FileConfigRespVO {
  return {
    id: row.id,
    name: row.name,
    storage: row.storage,
    master: row.master,
    config: config === null ? null : config.toResponse(),
    remark: row.remark,
    createTime: row.createTime,
  };
}

/** type 由服务端按文件名识别后覆盖。 */
export class FileCreateReqVO {
  @Field('long', notNull('文件配置编号不能为空'))
  configId!: bigint | null;

  @Field('string', notNull('文件路径不能为空'))
  path!: string | null;

  @Field('string', notNull('原文件名不能为空'))
  name!: string | null;

  @Field('string', notNull('文件 URL不能为空'))
  url!: string | null;

  @Field('string')
  type!: string | null;

  @Field('long')
  size!: bigint | null;
}

export interface FileRespVO {
  id: bigint;
  configId: bigint | null;
  path: string;
  name: string | null;
  url: string;
  type: string | null;
  size: bigint | null;
  createTime: Date;
}

export function fileResp(row: FileRow): FileRespVO {
  return {
    id: row.id,
    configId: row.configId,
    path: row.path,
    name: row.name,
    url: row.url,
    type: row.type,
    size: row.size,
    createTime: row.createTime,
  };
}

export interface FilePresignedUrlRespVO {
  configId: bigint;
  uploadUrl: string;
  url: string;
  path: string;
}
