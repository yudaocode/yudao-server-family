/**
 * `@RequestBody @Valid` 的绑定：Content-Type 判定 → 读取 JSON → 按 DTO 字段类型转换 → 校验。
 * 发生在守卫（登录、租户）之后、权限码判定之前，与 Spring MVC 的顺序一致。
 */
import { createParamDecorator, type ExecutionContext } from '@nestjs/common';
import type { Request } from 'express';

import { exception0, GlobalErrorCodes } from '../exception/service-exception.js';
import { absentValue, dtoFields, validateDto } from './dto.js';
import { bodyMissing, coerceField, decodeJsonBytes, requireObject } from './json-decode.js';
import { requestState } from './request-state.js';

/** MimeType#toString：type/subtype 小写，参数原样以 `;` 连接。 */
function describeContentType(header: string): string {
  const [type = '', ...params] = header.split(';').map((part) => part.trim());
  return [type.toLowerCase(), ...params.filter((param) => param !== '')].join(';');
}

/** MappingJackson2HttpMessageConverter 支持 application/json 与 application/*+json。 */
function isJsonContentType(type: string): boolean {
  return type === 'application/json' || /^application\/[^/;]+\+json$/.test(type);
}

/** 读取请求体并绑定到 DTO（`@RequestBody @Valid`）。 */
export function bindJsonBody<T extends object>(request: Request, dto: new () => T): T {
  const state = requestState(request);
  const bytes = state.body?.bytes ?? Buffer.alloc(0);
  const header = request.headers['content-type'];
  if (header === undefined || header === '') {
    // 没有 Content-Type：没有请求体时是 body 缺失，否则按 application/octet-stream 不支持
    if (bytes.length === 0) {
      throw bodyMissing();
    }
    throw exception0(
      GlobalErrorCodes.BAD_REQUEST.code,
      "请求类型不正确:Content-Type 'application/octet-stream' is not supported",
    );
  }
  const contentType = describeContentType(header);
  if (!isJsonContentType(contentType.split(';')[0] ?? '')) {
    throw exception0(GlobalErrorCodes.BAD_REQUEST.code, `请求类型不正确:Content-Type '${contentType}' is not supported`);
  }
  if (state.body?.overflow) {
    throw exception0(GlobalErrorCodes.BAD_REQUEST.code, '请求体过大，请调整后重试');
  }
  const root = requireObject(decodeJsonBytes(bytes));
  const instance = new dto();
  const target = instance as Record<string, unknown>;
  const fields = dtoFields(dto);
  for (const field of fields) {
    target[field.name] = absentValue(dto, field.name);
  }
  for (const [key, value] of Object.entries(root)) {
    const field = fields.find((item) => item.name === key);
    if (field) {
      target[field.name] = coerceField(field.kind, value, key);
    }
  }
  validateDto(instance);
  return instance;
}

/** 控制器参数装饰器：`@JsonBody(Dto) body: Dto`。 */
export const JsonBody = createParamDecorator((dto: new () => object, context: ExecutionContext) =>
  bindJsonBody(context.switchToHttp().getRequest<Request>(), dto),
);
