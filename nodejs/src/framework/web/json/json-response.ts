/**
 * 按 Jackson 的文本写出统一 JSON 响应，用于响应里带 {@link JavaValue}（`Map<String, Object>`）的接口：
 * 键的顺序、数字原文（1.0、9.0E-5）、Long 的字符串边界与字符串转义都与 Java 一致，`JSON.stringify` 做不到
 * （数组下标形式的键会被重排，整数值的 double 会丢掉小数点）。
 *
 * 其余值的规则同 `wire.ts` 的 `toWire`：bigint 按 NumberSerializer，Date 为毫秒时间戳，undefined 为 null，
 * 对象按插入顺序输出。字符串统一按 Jackson 转义（控制字符的十六进制大写）。
 */
import type { Request, Response } from 'express';

import { quoteJson } from '../../apilog/json.js';
import { JavaValue } from '../../common/util/json/json-value.js';
import { recordResult } from '../api-log.js';
import { longToWire } from '../wire.js';

/** 把响应对象写成 Jackson 风格的 JSON 文本。 */
export function toJacksonJson(value: unknown): string {
  if (value === undefined || value === null) {
    return 'null';
  }
  if (value instanceof JavaValue) {
    return value.toJson();
  }
  switch (typeof value) {
    case 'bigint': {
      const wire = longToWire(value);
      return typeof wire === 'number' ? String(wire) : quoteJson(wire);
    }
    case 'number':
      if (!Number.isFinite(value)) {
        throw new TypeError('响应里不能有非有限的 number');
      }
      return String(value);
    case 'boolean':
      return value ? 'true' : 'false';
    case 'string':
      return quoteJson(value);
    case 'object':
      break;
    default:
      throw new TypeError(`响应里不能有 ${typeof value} 类型的值`);
  }
  if (value instanceof Date) {
    return String(value.getTime());
  }
  if (Array.isArray(value) || value instanceof Set) {
    return `[${[...(value as Iterable<unknown>)].map((item) => toJacksonJson(item)).join(',')}]`;
  }
  return `{${Object.entries(value).map(([key, item]) => `${quoteJson(key)}:${toJacksonJson(item)}`).join(',')}}`;
}

/**
 * 写出成功的 CommonResult（HTTP 200）。控制器用 `@Res()` 取得响应对象并直接调用，因为全局的 WireInterceptor 会先把返回值
 * 转成 `JSON.stringify` 可写的值；结果码照常记进访问日志。
 */
export function sendSuccessJson(request: Request, response: Response, data: unknown): void {
  recordResult(request, { code: 0, data: null, msg: '' });
  response.status(200).type('application/json').send(`{"code":0,"data":${toJacksonJson(data)},"msg":""}`);
}
