/**
 * `@RequestBody @Valid` 的绑定：Content-Type 判定 → 读取 JSON → 按 DTO 字段类型转换 → 校验。
 * 发生在守卫（登录、租户）之后、权限码判定之前，与 Spring MVC 的顺序一致。
 */
import { createParamDecorator, type ExecutionContext } from '@nestjs/common';
import type { Request } from 'express';

import { exception0, GlobalErrorCodes, typeMismatch } from '../../common/exception/service-exception.js';
import { absentValue, dtoFields, validateDto } from './dto.js';
import { bodyMissing, coerceField, JsonNumber, type JsonValue } from '../json/json-decode.js';
import { bindJsonObjectStream } from '../json/json-stream.js';
import { requestState } from '../request-state.js';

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
  const instance = new dto();
  const target = instance as Record<string, unknown>;
  const fields = dtoFields(dto);
  for (const field of fields) {
    target[field.name] = absentValue(dto, field.name);
  }
  // Jackson 边读边绑定：先出现的成员先转换，重复的键逐次赋值（最后一个生效，前一个的类型错误照报）
  bindJsonObjectStream(bytes.toString('utf8'), fields, (name, value) => {
    target[name] = value;
  });
  validateDto(instance);
  return instance;
}

/** 按成员在文档里的顺序逐个转换、赋值，遇到第一个错误即停；类型错误的路径带上 prefix。 */
function assignFields<T extends object>(dto: new () => T, object: { [key: string]: JsonValue }, prefix: string): T {
  const instance = new dto();
  const target = instance as Record<string, unknown>;
  const fields = dtoFields(dto);
  for (const field of fields) {
    target[field.name] = absentValue(dto, field.name);
  }
  for (const [key, value] of Object.entries(object)) {
    const field = fields.find((item) => item.name === key);
    if (field) {
      target[field.name] = coerceField(field.kind, value, prefix + key);
    }
  }
  return instance;
}

/**
 * 嵌套对象（`@Valid` 的 POJO 字段，DTO 里登记为 `any`）按同样的规则转换，类型错误带完整路径（如 `table.scene`）。
 * 不是对象时报「请求参数类型错误:路径」；JSON null 为 null。只转换不校验，由调用方按 Java 的顺序调用 validateDto。
 */
export function bindNestedObject<T extends object>(value: JsonValue, dto: new () => T, path: string): T | null {
  if (value === null) {
    return null;
  }
  if (typeof value !== 'object' || Array.isArray(value) || value instanceof JsonNumber) {
    throw typeMismatch(path);
  }
  return assignFields(dto, value, `${path}.`);
}

/** 嵌套的对象数组（`List<@Valid POJO>`）：不是数组时报「请求参数类型错误:路径」；成员下标从 0 开始，JSON null 成员为 null。 */
export function bindNestedList<T extends object>(value: JsonValue, dto: new () => T, path: string): Array<T | null> | null {
  if (value === null) {
    return null;
  }
  if (!Array.isArray(value)) {
    throw typeMismatch(path);
  }
  return value.map((item, index) => bindNestedObject(item, dto, `${path}[${index}]`));
}

/** 控制器参数装饰器：`@JsonBody(Dto) body: Dto`。 */
export const JsonBody = createParamDecorator((dto: new () => object, context: ExecutionContext) =>
  bindJsonBody(context.switchToHttp().getRequest<Request>(), dto),
);
