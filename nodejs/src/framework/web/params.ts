/**
 * 请求参数，对应 Servlet `request.getParameterValues`：查询串在前，再接请求体里的参数。JSON 体不算参数。
 *
 * 请求体参数按 Tomcat Request#parseParameters：只在 POST 时读 `application/x-www-form-urlencoded` 表单体，
 * 上限是 Tomcat 默认 maxPostSize 2 MiB（超限时没有请求体参数，查询串照常）。multipart/form-data 的文本字段对任何方法
 * 都是参数（multipart.ts）。
 */
import type { Request } from 'express';

import { missingParam } from '../exception/service-exception.js';
import { isMultipartFormData, multipartFormOf } from './multipart.js';
import { requestState, tryRequestState } from './request-state.js';

/** Tomcat 默认 maxPostSize。 */
export const FORM_MAX_POST_SIZE = 2 * 1024 * 1024;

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
