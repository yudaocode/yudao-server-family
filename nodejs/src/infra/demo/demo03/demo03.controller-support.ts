import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../../framework/web/binding/request-params.js';
import type { WebContext } from '../../../framework/web/web-context.js';
import type { Demo03StudentPageQuery } from './demo03.repository.js';

/** Demo03Student*PageReqVO（@Valid）：分页与导出共用，normal、erp、inner 的字段相同。 */
export function bindDemo03StudentPageQuery(ctx: WebContext): Demo03StudentPageQuery {
  const query = ctx.query();
  const page = query.page(true);
  const name = query.string('name');
  const sex = query.int('sex');
  const description = query.string('description');
  const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
  query.done();
  return { page, name, sex, description, createTime };
}
