/**
 * 请求体里 `Map<String, Object>` 成员的读取（如 `NotifyTemplateSendReqVO.templateParams`）。
 *
 * 通用的 `@JsonBody` 先用 `JSON.parse` 解析，对象的键顺序（数组下标形式的键会被重排）与数字的 Java 类型
 * （Integer、Long、BigInteger、Double）在那一步已经丢失。这里在 DTO 绑定之外，把成员按 Jackson 的 LinkedHashMap 重新读一遍，
 * DTO 里对应字段用 `@Field('any')` 登记（只占位，不校验）。
 *
 * Map 字段收到对象以外的值（Jackson 2.21.4 MapDeserializer 实跑）：空串与只含不大于 U+0020 字符的字符串按空串强制转换
 * 失败，报「请求参数类型错误:」；其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。
 */
import { createParamDecorator, type ExecutionContext } from '@nestjs/common';
import type { Request } from 'express';

import { exception0, GlobalErrorCodes, ServiceException, SystemError, typeMismatch } from '../../common/exception/service-exception.js';
import { jacksonBlank, JavaJsonLimitError, JavaJsonSyntaxError, type JavaValue, parseJavaJson } from '../../common/util/json/json-value.js';
import { bindJsonBody } from './request-body.js';
import { requestState } from '../request-state.js';

/** 请求体字节里根对象的 member，按 Map<String, Object> 读取；没有该成员或为 null 时是 JavaValue.NULL。 */
export function readJavaMapMember(bytes: Buffer, member: string): JavaValue {
  let text = bytes.toString('utf8');
  if (text.charCodeAt(0) === 0xfeff) {
    text = text.slice(1);
  }
  let root: JavaValue;
  try {
    root = parseJavaJson(text);
  } catch (error) {
    if (error instanceof JavaJsonLimitError || error instanceof JavaJsonSyntaxError) {
      throw new SystemError(`请求体 JSON 无法按 Jackson 读取：${error.message}`, { cause: error });
    }
    throw error;
  }
  const value = root.get(member);
  if (value.isNull || value.kind === 'object') {
    return value;
  }
  const stringValue = value.text;
  if (stringValue !== null && jacksonBlank(stringValue)) {
    throw exception0(GlobalErrorCodes.BAD_REQUEST.code, '请求参数类型错误:');
  }
  throw typeMismatch(member);
}

/** `@RequestBody @Valid` 的绑定结果加上按 Map<String, Object> 读取的成员。 */
export interface BoundWithMap<T> {
  readonly dto: T;
  readonly map: JavaValue;
}

/** 校验失败（MethodArgumentNotValidException）：请求参数不正确:{message}。 */
function isValidationFailure(error: unknown): boolean {
  return error instanceof ServiceException && error.code === GlobalErrorCodes.BAD_REQUEST.code && error.message.startsWith('请求参数不正确:');
}

/**
 * 绑定请求体并读取 Map 成员。Jackson 先反序列化整个对象（类型错误在此抛出），之后才做 Bean Validation，所以 Map 成员的
 * 类型错误先于字段校验失败；其它字段的类型错误、请求体缺失与语法错误仍按通用绑定的结果（同一请求同时有多处类型错误时
 * Jackson 按文档里出现的顺序报第一个，这里先报其它字段的）。
 */
export function bindJsonBodyWithJavaMap<T extends object>(request: Request, dto: new () => T, member: string): BoundWithMap<T> {
  const bytes = (): Buffer => requestState(request).body?.bytes ?? Buffer.alloc(0);
  let bound: T;
  try {
    bound = bindJsonBody(request, dto);
  } catch (error) {
    if (isValidationFailure(error)) {
      readJavaMapMember(bytes(), member);
    }
    throw error;
  }
  return { dto: bound, map: readJavaMapMember(bytes(), member) };
}

/** 控制器参数装饰器：`@JsonBodyWithJavaMap(Dto, 'member') body: BoundWithMap<Dto>`。 */
export const JsonBodyWithJavaMap = createParamDecorator((arg: { dto: new () => object; member: string }, context: ExecutionContext) =>
  bindJsonBodyWithJavaMap(context.switchToHttp().getRequest<Request>(), arg.dto, arg.member),
);
