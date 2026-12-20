/**
 * 站内信模板参数：内容里的参数名解析（NotifyTemplateServiceImpl）、内容格式化（hutool StrUtil.format）、
 * params 列（`List<String>` + JacksonTypeHandler）与 template_params 列（`Map<String, Object>`）的读写。
 * 与 Go system/notify/params.go 同一套规则，对照 Jackson 2.21.4、hutool 5.8.48 的 NotifyProbe 实跑。
 */
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { quoteJson } from '../../framework/apilog/java-json.js';
import { JavaValue, parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { hasText } from '../../framework/common/util/string/string.js';

/**
 * NotifyTemplateServiceImpl.PATTERN_PARAMS `\{(.*?)}`：预编译的 Pattern 不带 DOTALL，`.` 不匹配 Java 的行终止符
 * \n、\r、U+0085、U+2028、U+2029（\t、\v 等其它控制字符照常匹配；NotifyProbe 实跑）。
 */
const PARAMS_PATTERN = /\{([^\n\r\u0085\u2028\u2029]*?)\}/gu;

/** NotifyTemplateServiceImpl#parseTemplateContentParams：按出现顺序取出全部参数名（可重复）。 */
export function parseTemplateContentParams(content: string): string[] {
  return [...content.matchAll(PARAMS_PATTERN)].map((match) => match[1] ?? '');
}

/**
 * NotifyTemplateServiceImpl#formatNotifyTemplateContent（hutool StrUtil.format(template, map)）：参数为 null 或空时原样返回；
 * 否则按 Map 的顺序逐个把 `{键}` 全部替换成值的 Java toString，值为 null 的键跳过。替换是依次进行的，前面替换进去的文本里的
 * `{键}` 也会被后面的键替换。
 */
export function formatNotifyTemplateContent(content: string, params: JavaValue): string {
  if (params.kind !== 'object') {
    return content;
  }
  let result = content;
  for (const key of params.keys()) {
    const value = params.get(key);
    if (value.isNull) {
      continue;
    }
    // split/join：String#replaceAll 会解释替换文本里的 `$`
    result = result.split(`{${key}}`).join(value.toJavaString());
  }
  return result;
}

/** 模板参数名列表写库（JacksonTypeHandler，`List<String>` 写成 JSON 数组）。 */
export function encodeParams(params: readonly string[]): string {
  return `[${params.map((param) => quoteJson(param)).join(',')}]`;
}

/**
 * 读取模板参数名列表（JacksonTypeHandler，`List<String>`）：NULL 与空白文本（AbstractJsonTypeHandler 按 MyBatis-Plus
 * StringUtils.isBlank，即 Character.isWhitespace）为 null。成员按 Jackson StringDeserializer：字符串原样，数字取输入里的
 * 原文、布尔为 true/false，null 保留；对象与数组报错。只读第一个根值，其后的文本或第二个根值忽略。经接口写入的列总是字符串
 * 数组，其它写法只来自历史或导入的数据。
 */
export function decodeParams(text: string | null): Array<string | null> | null {
  if (text === null || !hasText(text)) {
    return null;
  }
  const value = parseJavaJson(text);
  if (value.isNull) {
    return null;
  }
  if (value.kind !== 'array') {
    throw new SystemError('模板的 params 不是字符串数组');
  }
  const params: Array<string | null> = [];
  for (let i = 0; i < value.size; i++) {
    const item = value.at(i);
    switch (item.kind) {
      case 'null':
        params.push(null);
        break;
      case 'object':
      case 'array':
        throw new SystemError('模板的 params 不是字符串数组');
      case 'string':
      case 'bool':
        params.push(item.toJavaString());
        break;
      default:
        params.push(item.numberSource ?? item.toJavaString());
    }
  }
  return params;
}

/** 读取站内信的模板参数（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null。 */
export function decodeTemplateParams(text: string | null): JavaValue {
  if (text === null || !hasText(text)) {
    return JavaValue.NULL;
  }
  const value = parseJavaJson(text);
  if (!value.isNull && value.kind !== 'object') {
    throw new SystemError('system_notify_message.template_params 不是 JSON 对象');
  }
  return value;
}
