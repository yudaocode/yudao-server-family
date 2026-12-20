import { Field, notNull } from '../../framework/web/binding/dto.js';
import type { DataSourceConfig } from './data-source-config.service.js';

export class DataSourceConfigSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('数据源名称不能为空'))
  name!: string | null;

  @Field('string', notNull('数据源连接不能为空'))
  url!: string | null;

  @Field('string', notNull('用户名不能为空'))
  username!: string | null;

  @Field('string', notNull('密码不能为空'))
  password!: string | null;
}

/** DataSourceConfigRespVO（不含密码）。主库的 createTime 为 null。 */
export interface DataSourceConfigRespVO {
  id: bigint;
  name: string;
  url: string;
  username: string;
  createTime: Date | null;
}

export function dataSourceConfigResp(config: DataSourceConfig): DataSourceConfigRespVO {
  return { id: config.id, name: config.name, url: config.url, username: config.username, createTime: config.createTime };
}
