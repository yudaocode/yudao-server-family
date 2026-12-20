/**
 * `@RequestParam(name = "name", defaultValue = "默认值") Integer name`（Spring 6.2.19 实跑，同 Go `Params.DefaultInt`）。
 * 转换得到 null 时 Spring 套用默认值：
 *   - 缺参，或只有一个值且去掉全部空白后为空：默认值（转换服务失败后回退到 CustomNumberEditor，空白按 null）；
 *   - 多个值：第一个值是字面空串时默认值（转换服务取第一个元素，空串得到 null），第一个值能转换时取它、忽略其余；
 *     其余情况（包括第一个值只有空白）回退到按逗号拼接后的整串转换，报 String[] 类型错误；
 *   - 单个值转换失败同 `@RequestParam Integer`。
 */
import type { Request } from 'express';

import { typeMismatch } from '../../common/exception/service-exception.js';
import { trimAllWhitespace } from '../../common/util/string/string.js';
import { allParameterValues, allParameters, parameterValues } from './params.js';
import { optionalInt, type ParamSource, springNumberError } from './request-params.js';

export function defaultInt(source: ParamSource, name: string, defaultValue: number): number {
  const values = source.all(name);
  const first = values[0];
  if (first === undefined || (values.length === 1 && trimAllWhitespace(first) === '') || (values.length > 1 && first === '')) {
    return defaultValue;
  }
  if (values.length > 1 && trimAllWhitespace(first) === '') {
    throw typeMismatch(
      `Method parameter '${name}': Failed to convert value of type 'java.lang.String[]' to required type 'java.lang.Integer'; ` +
        springNumberError(trimAllWhitespace(values.join(','))),
    );
  }
  return optionalInt(source, name) ?? defaultValue;
}

/** 请求参数的来源（查询串在前、表单体在后，`name` 不存在时回退 `name[]`）。 */
export function requestParamSource(request: Request): ParamSource {
  return {
    all: (name) => allParameterValues(request, name),
    raw: (name) => parameterValues(request, name),
    names: () => allParameters(request).map(([name]) => name),
  };
}

/** `@RequestParam(name = "name", defaultValue = "...") Integer name`。 */
export function defaultIntParam(request: Request, name: string, defaultValue: number): number {
  return defaultInt(requestParamSource(request), name, defaultValue);
}
