/**
 * 接口文档的响应结构：响应 VO 是 TypeScript 接口，运行时没有字段元数据。固定路由的 data 结构由
 * scripts/gen-openapi-responses.mjs 生成，代码生成物与文件响应按这里的写法另行声明。
 */
import { ApiOkResponse, type SchemaObject } from '@nestjs/swagger';

/** Long：超出 JS 安全范围时按字符串返回（json-response.ts）。 */
export const LONG_SCHEMA = { oneOf: [{ type: 'integer', format: 'int64' }, { type: 'string' }] } satisfies SchemaObject;

/** LocalDateTime、Date：毫秒时间戳。 */
export const TIME_SCHEMA = { type: 'integer', format: 'int64' } satisfies SchemaObject;

/** LocalDate：[年, 月, 日]。 */
export const DATE_SCHEMA = { type: 'array', items: { type: 'integer' } } satisfies SchemaObject;

export function listSchema(items: SchemaObject): SchemaObject {
  return { type: 'array', items };
}

/** PageResult。 */
export function pageSchema(items: SchemaObject): SchemaObject {
  return { type: 'object', properties: { list: listSchema(items), total: LONG_SCHEMA } };
}

/** CommonResult：data 为 schema 所述结构；不传时只声明外层，不限定 data。 */
export function ApiResult(data: SchemaObject | { $ref: string } = {}): MethodDecorator {
  return ApiOkResponse({
    schema: { type: 'object', properties: { code: { type: 'integer' }, msg: { type: 'string' }, data } },
  });
}

/** 文件内容，不包 CommonResult；默认是 Excel 下载。 */
export function ApiFile(contentType = 'application/vnd.ms-excel'): MethodDecorator {
  return ApiOkResponse({ content: { [contentType]: { schema: { type: 'string', format: 'binary' } } } });
}
