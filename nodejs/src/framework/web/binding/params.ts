/**
 * 请求参数，对应 Servlet `request.getParameterValues`：查询串在前，再接请求体里的参数。JSON 体不算参数。
 *
 * 请求体参数按 Tomcat Request#parseParameters：POST 时读 `application/x-www-form-urlencoded` 表单体，
 * 上限是 Tomcat 默认 maxPostSize 2 MiB（超限时没有请求体参数，查询串照常）；PUT、PATCH、DELETE 的表单体由 Spring Boot 的
 * FormContentFilter 合入。multipart/form-data 的文本字段对任何方法都是参数（multipart.ts）。
 */
import type { Request } from 'express';

import { missingParam } from '../../common/exception/service-exception.js';
import { isMultipartFormData, multipartFormOf } from './multipart.js';
import { requestState, tryRequestState } from '../request-state.js';

/** Tomcat 默认 maxPostSize。 */
export const FORM_MAX_POST_SIZE = 2 * 1024 * 1024;

/** FormContentFilter 处理的方法（Spring 6.2 `FormContentFilter#HTTP_METHODS`）。 */
const FORM_CONTENT_METHODS: ReadonlySet<string> = new Set(['PUT', 'PATCH', 'DELETE']);

/** 解析 `a=1&b=2` 形式（`+` 为空格，百分号编码按 UTF-8 解码；解码失败的项跳过，同 Tomcat）。 */
export function parseUrlEncoded(text: string): Array<[string, string]> {
  const result: Array<[string, string]> = [];
  for (const pair of text.split('&')) {
    if (pair === '') {
      continue;
    }
    const index = pair.indexOf('=');
    const rawName = index >= 0 ? pair.slice(0, index) : pair;
    const rawValue = index >= 0 ? pair.slice(index + 1) : '';
    try {
      const name = decodeURIComponent(rawName.replaceAll('+', ' '));
      const value = decodeURIComponent(rawValue.replaceAll('+', ' '));
      if (name !== '') {
        result.push([name, value]);
      }
    } catch {
      // Tomcat 跳过解码失败的参数
    }
  }
  return result;
}

const HEX = '0123456789ABCDEF';

/** URLEncoder.encode(text, UTF_8)：字母数字与 `.-*_` 原样，空格为 `+`，其余按 UTF-8 字节 %XX（大写）。 */
export function javaUrlEncode(text: string): string {
  let out = '';
  for (const byte of Buffer.from(text, 'utf8')) {
    if (
      (byte >= 0x61 && byte <= 0x7a) ||
      (byte >= 0x41 && byte <= 0x5a) ||
      (byte >= 0x30 && byte <= 0x39) ||
      byte === 0x2e ||
      byte === 0x2d ||
      byte === 0x2a ||
      byte === 0x5f
    ) {
      out += String.fromCharCode(byte);
    } else if (byte === 0x20) {
      out += '+';
    } else {
      out += `%${HEX[byte >> 4]}${HEX[byte & 0xf]}`;
    }
  }
  return out;
}

function queryParams(request: Request): Array<[string, string]> {
  const url = request.originalUrl;
  const index = url.indexOf('?');
  return index >= 0 ? parseUrlEncoded(url.slice(index + 1)) : [];
}

function formParams(request: Request): Array<[string, string]> {
  const state = requestState(request);
  if (state.formParams !== null) {
    return state.formParams;
  }
  let params: Array<[string, string]> = [];
  const contentType = (request.headers['content-type'] ?? '').split(';')[0]?.trim().toLowerCase();
  if (isMultipartFormData(request.headers['content-type'])) {
    // Tomcat 先判 multipart、后判 parseBodyMethods：任何方法都解析；失败时没有请求体参数
    params = (multipartFormOf(request)?.params ?? []).map(([name, value]) => [name, value]);
  } else if (request.method === 'POST' && contentType === 'application/x-www-form-urlencoded' && state.body !== null) {
    if (!state.body.overflow && state.body.bytes.length <= FORM_MAX_POST_SIZE) {
      params = parseUrlEncoded(state.body.bytes.toString('utf8'));
    }
  } else if (FORM_CONTENT_METHODS.has(request.method) && contentType === 'application/x-www-form-urlencoded' && state.body !== null) {
    // Spring Boot 默认的 FormContentFilter（在 Spring Security 与访问日志之前）：PUT、PATCH、DELETE 的表单体经
    // FormHttpMessageConverter 读出后合入参数表，排在查询串之后，不受 maxPostSize 限制（超过本服务请求体上限的不读）
    if (!state.body.overflow) {
      params = parseUrlEncoded(state.body.bytes.toString('utf8'));
    }
  }
  state.formParams = params;
  return params;
}

/**
 * Servlet 参数表的全部（名字, 值），查询串在前（API 日志的 getParamMap）。认证中间件之前结束的请求还没有请求状态，
 * 只取查询串。
 */
export function allParameters(request: Request): Array<[string, string]> {
  const query = queryParams(request);
  return tryRequestState(request) === null ? query : [...query, ...formParams(request)];
}

/** 某个参数的全部原始值（查询串在前）。 */
export function parameterValues(request: Request, name: string): string[] {
  const values: string[] = [];
  for (const [key, value] of queryParams(request)) {
    if (key === name) {
      values.push(value);
    }
  }
  for (const [key, value] of formParams(request)) {
    if (key === name) {
      values.push(value);
    }
  }
  return values;
}

/** Servlet getParameter：第一个值，不存在时为 null。 */
export function parameter(request: Request, name: string): string | null {
  return parameterValues(request, name)[0] ?? null;
}

/**
 * `@RequestParam(required = false) String name`：多个值按 Spring 把 String[] 转成 String 的规则用 `,` 连接；
 * `name` 完全不存在时回退读取 `name[]`（Spring 6.2 RequestParamMethodArgumentResolver#resolveName）。
 * 不存在时为 null，`?name=` 得到空串。
 */
export function optionalStringParam(request: Request, name: string): string | null {
  const values = allParameterValues(request, name);
  return values.length === 0 ? null : values.join(',');
}

/** `name` 的全部原始值；`name` 完全不存在时回退读取 `name[]`，两者都有时只用 `name`。 */
export function allParameterValues(request: Request, name: string): string[] {
  const values = parameterValues(request, name);
  return values.length > 0 ? values : parameterValues(request, `${name}[]`);
}

/** `@RequestParam("name") String name`：缺参时报「请求参数缺失:name」。 */
export function requiredStringParam(request: Request, name: string): string {
  const value = optionalStringParam(request, name);
  if (value === null) {
    throw missingParam(name);
  }
  return value;
}

/**
 * Spring ServletServerHttpRequest#getBody 对表单 POST 的处理：Content-Type 含 `application/x-www-form-urlencoded`
 * （区分大小写）的 POST 请求，`@RequestBody String` 读到的是按参数表重新拼出的 `name=value&…`——名字按首次出现的顺序
 * （查询串在前），每个名字依次写出它的全部值，名字与值都按 URLEncoder 编码。其它请求返回 null（调用方读原始请求体）。
 */
export function formPostBody(request: Request): string | null {
  if (request.method !== 'POST' || !(request.headers['content-type'] ?? '').includes('application/x-www-form-urlencoded')) {
    return null;
  }
  const grouped = new Map<string, string[]>();
  for (const [name, value] of allParameters(request)) {
    const values = grouped.get(name);
    if (values === undefined) {
      grouped.set(name, [value]);
    } else {
      values.push(value);
    }
  }
  const parts: string[] = [];
  for (const [name, values] of grouped) {
    for (const value of values) {
      parts.push(`${javaUrlEncode(name)}=${javaUrlEncode(value)}`);
    }
  }
  return parts.join('&');
}
