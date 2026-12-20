import { invalidFormat, typeMismatch } from '../../framework/common/exception/service-exception.js';
import { Field } from '../../framework/web/binding/dto.js';
import { JsonNumber, type JsonValue } from '../../framework/web/json/json-decode.js';

/** SocialWxaSubscribeMessageSendReqDTO：控制器的 @RequestBody 没有 @Valid，字段上的 @NotNull、@NotEmpty 不校验。 */
export class SocialWxaSubscribeMessageSendReqDTO {
  @Field('long')
  userId!: bigint | null;

  @Field('integer')
  userType!: number | null;

  @Field('string')
  templateTitle!: string | null;

  @Field('string')
  page!: string | null;

  /** Map<String, String>，绑定后的原始 JSON，用 {@link toMessageMap} 转换。 */
  @Field('any')
  messages!: JsonValue;
}

/**
 * Jackson 把请求里的对象读成 Map<String, String>：值是字符串、数字（原文）、布尔（true、false）或 null，对象、数组报类型错误；
 * 整体为 null 得 null，空串、非对象报类型错误。键按请求里的顺序（JS 对象把整数形式的键排在前面，订阅消息的键是
 * thing1、amount2 这类标识符，不受影响）。
 */
export function toMessageMap(value: JsonValue): Map<string, string | null> | null {
  if (value === null) {
    return null;
  }
  if (value === '') {
    throw invalidFormat('');
  }
  if (typeof value !== 'object' || Array.isArray(value) || value instanceof JsonNumber) {
    throw typeMismatch('messages');
  }
  const result = new Map<string, string | null>();
  for (const [key, item] of Object.entries(value)) {
    if (item === null || typeof item === 'string') {
      result.set(key, item);
    } else if (item instanceof JsonNumber) {
      result.set(key, item.source);
    } else if (typeof item === 'boolean') {
      result.set(key, item ? 'true' : 'false');
    } else {
      throw typeMismatch(`messages.${key}`);
    }
  }
  return result;
}
