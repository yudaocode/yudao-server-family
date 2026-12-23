/**
 * 请求 DTO 的字段登记与校验（Java VO 的字段类型与 Bean Validation 注解）。
 *
 * `@Field(类型, ...规则)` 一次写清 Java 字段类型与校验注解：
 *   - 类型决定 Jackson 的标量转换（json-decode.ts）；
 *   - 规则由 class-validator 执行，文案取自 Java VO 的注解；
 *   - 多个字段违规时按字段声明顺序取第一个；同一字段按规则的书写顺序取第一个（Java 不保证这两个顺序，
 *     记在 nodejs/AGENTS.md「与 Java 的差异」，共用 E2E 只断言单字段失败）。
 * DTO 可实现 `check()` 对应 Java 的 @AssertTrue，在字段校验通过后调用。
 */
import { ApiProperty } from '@nestjs/swagger';
import { registerDecorator, type ValidationArguments, validateSync } from 'class-validator';

import { invalidParam } from '../../common/exception/service-exception.js';
import { javaTrim } from '../../common/util/string/string.js';
import { isParsableUrl } from '../../common/util/http/url-spec.js';
import { type FieldKind } from '../json/json-decode.js';

/** 一条校验规则：返回 true 表示通过。null 值的处理由各规则自己决定（同 Bean Validation）。 */
export interface Rule {
  readonly message: string;
  test(value: unknown): boolean;
}

/** @NotNull。 */
export function notNull(message: string): Rule {
  return { message, test: (value) => value !== null && value !== undefined };
}

/** @NotEmpty（字符串）：不为 null 且长度大于 0。 */
export function notEmpty(message: string): Rule {
  return { message, test: (value) => typeof value === 'string' && value.length > 0 };
}

/** @NotBlank：不为 null 且 String#trim 后长度大于 0（Hibernate NotBlankValidator）。 */
export function notBlank(message: string): Rule {
  return { message, test: (value) => typeof value === 'string' && javaTrim(value).length > 0 };
}

/** Hibernate Validator 8 AbstractEmailValidator 的本地部分与域名正则（不区分大小写）。 */
const EMAIL_LOCAL =
  /^(?:[a-z0-9!#$%&'*+/=?^_`{|}~\u0080-\uFFFF-]+|"(?:[a-z0-9!#$%&'*.(),<>[\]:;  @+/=?^_`{|}~\u0080-\uFFFF-]|\\\\|\\")+")(?:\.(?:[a-z0-9!#$%&'*+/=?^_`{|}~\u0080-\uFFFF-]+|"(?:[a-z0-9!#$%&'*.(),<>[\]:;  @+/=?^_`{|}~\u0080-\uFFFF-]|\\\\|\\")+"))*$/iu;
const EMAIL_DOMAIN =
  /^(?:[a-z\u0080-\uFFFF0-9!#$%&'*+/=?^_`{|}~]-*)*[a-z\u0080-\uFFFF0-9!#$%&'*+/=?^_`{|}~]+(?:\.(?:[a-z\u0080-\uFFFF0-9!#$%&'*+/=?^_`{|}~]-*)*[a-z\u0080-\uFFFF0-9!#$%&'*+/=?^_`{|}~]+)*$/iu;
/** 方括号里的地址：`[IPv4]` 只看四段 1 到 3 位数字，`[IPv6:…]` 取自 DomainNameUtil.IP_V6_DOMAIN。 */
const IPV4 = String.raw`(?:(?:25[0-5]|(?:2[0-4]|1?[0-9])?[0-9])\.){3}(?:25[0-5]|(?:2[0-4]|1?[0-9])?[0-9])`;
const IPV6 = [
  '(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}',
  '(?:[0-9a-f]{1,4}:){1,7}:',
  '(?:[0-9a-f]{1,4}:){1,6}:[0-9a-f]{1,4}',
  '(?:[0-9a-f]{1,4}:){1,5}(?::[0-9a-f]{1,4}){1,2}',
  '(?:[0-9a-f]{1,4}:){1,4}(?::[0-9a-f]{1,4}){1,3}',
  '(?:[0-9a-f]{1,4}:){1,3}(?::[0-9a-f]{1,4}){1,4}',
  '(?:[0-9a-f]{1,4}:){1,2}(?::[0-9a-f]{1,4}){1,5}',
  '[0-9a-f]{1,4}:(?::[0-9a-f]{1,4}){1,6}',
  ':(?:(?::[0-9a-f]{1,4}){1,7}|:)',
  'fe80:(?::[0-9a-f]{0,4}){0,4}%[0-9a-z]+',
  `::(?:ffff(?::0{1,4})?:)?${IPV4}`,
  `(?:[0-9a-f]{1,4}:){1,4}:${IPV4}`,
].join('|');
const EMAIL_ADDRESS_LITERAL = new RegExp(String.raw`^\[(?:[0-9]{1,3}(?:\.[0-9]{1,3}){3}|IPv6:(?:${IPV6}))\]$`, 'i');

/**
 * Hibernate @Email 的判定：空值通过；按最后一个 @ 拆成本地部分（不超过 64）与域名（不超过 255，单段不超过 63）。
 * Java 还用 IDN.toASCII 拒绝含未分配字符、从右到左文字与其它字符混排、转码后超长的国际化域名，这里没有实现。
 */
export function isEmail(value: string): boolean {
  if (value === '') {
    return true;
  }
  const at = value.lastIndexOf('@');
  if (at < 0) {
    return false;
  }
  const local = value.slice(0, at);
  const domain = value.slice(at + 1);
  if (local.length > 64 || !EMAIL_LOCAL.test(local)) {
    return false;
  }
  if (domain === '' || domain.endsWith('.') || domain.length > 255) {
    return false;
  }
  if (domain.split('.').some((label) => label.length > 63)) {
    return false;
  }
  return EMAIL_DOMAIN.test(domain) || EMAIL_ADDRESS_LITERAL.test(domain);
}

/** @Email：null 与空串通过。 */
export function email(message: string): Rule {
  return { message, test: (value) => value === null || value === undefined || (typeof value === 'string' && isEmail(value)) };
}

/** @Length / @Size（字符串）：null 通过；按 Java String#length（UTF-16 码元）计数。 */
export function length(min: number, max: number, message: string): Rule {
  return {
    message,
    test: (value) => value === null || value === undefined || (typeof value === 'string' && value.length >= min && value.length <= max),
  };
}

/** @Pattern：null 通过；整串匹配（Java Matcher#matches）。 */
export function pattern(regex: RegExp, message: string): Rule {
  const anchored = new RegExp(`^(?:${regex.source})$`, regex.flags.replace('g', ''));
  return {
    message,
    test: (value) => value === null || value === undefined || (typeof value === 'string' && anchored.test(value)),
  };
}

/** yudao ValidationUtils#PATTERN_MOBILE。 */
const MOBILE =
  /^(?:(?:\+|00)86)?1(?:(?:3[\d])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[\d])|(?:9[0-3,5-9]))\d{8}$/;

/** yudao @Mobile：null 与空串通过；否则不能是纯空白且须匹配手机号正则。 */
export function mobile(message: string): Rule {
  return {
    message,
    test: (value) =>
      value === null ||
      value === undefined ||
      value === '' ||
      (typeof value === 'string' && javaTrim(value) !== '' && MOBILE.test(value)),
  };
}

/** Hibernate @URL（不限协议、主机、端口）：null 与空串通过；否则须能按 java.net.URL 解析。 */
export function url(message: string): Rule {
  return {
    message,
    test: (value) => value === null || value === undefined || value === '' || (typeof value === 'string' && isParsableUrl(value)),
  };
}

/** @InEnum（整数取值）：null 通过。文案按 yudao InEnumValidator：「必须在指定范围 [..]」。 */
export function inEnum(values: readonly number[], message = `必须在指定范围 [${values.join(', ')}]`): Rule {
  return { message, test: (value) => value === null || value === undefined || values.includes(value as number) };
}

interface FieldMeta {
  readonly name: string;
  readonly kind: FieldKind;
  readonly rules: readonly Rule[];
}

const FIELDS = Symbol('yudaoDtoFields');

type DtoPrototype = { [FIELDS]?: FieldMeta[] };

/** 登记一个请求字段：Java 字段类型与校验规则（按书写顺序）。 */
export function Field(kind: FieldKind, ...rules: Rule[]): PropertyDecorator {
  return (target: object, propertyKey: string | symbol) => {
    if (typeof propertyKey !== 'string') {
      throw new TypeError('DTO 字段名必须是字符串');
    }
    const prototype = target as DtoPrototype;
    const own = Object.prototype.hasOwnProperty.call(prototype, FIELDS) ? prototype[FIELDS] : undefined;
    const fields = own ?? [...(prototype[FIELDS] ?? [])];
    fields.push({ name: propertyKey, kind, rules });
    prototype[FIELDS] = fields;
    // 复用绑定器的字段类型和必填校验，避免另写一份请求 DTO。
    const type = ({ string: 'string', integer: 'integer', long: 'integer', boolean: 'boolean', longSet: 'integer',
      stringList: 'string', dateTime: 'string', localDate: 'string', any: Object } as const)[kind];
    ApiProperty({ type, isArray: kind === 'longSet' || kind === 'stringList', required: rules.some((rule) => !rule.test(null)) })(target, propertyKey);
    if (rules.length === 0) {
      return;
    }
    registerDecorator({
      name: 'javaRules',
      target: target.constructor,
      propertyName: propertyKey,
      validator: {
        validate: (value: unknown) => rules.every((rule) => rule.test(value)),
        defaultMessage: (args?: ValidationArguments) =>
          rules.find((rule) => !rule.test(args?.value))?.message ?? '',
      },
    });
  };
}

const INITIALS = Symbol('yudaoDtoInitials');

type InitialPrototype = { [INITIALS]?: Map<string, () => unknown> };

/** Java 字段的初始值（如 `Set<Long> menuIds = Collections.emptySet()`）：请求里没有该字段时取这个值，显式 null 仍为 null。 */
export function Initial(value: () => unknown): PropertyDecorator {
  return (target: object, propertyKey: string | symbol) => {
    const prototype = target as InitialPrototype;
    const own = Object.prototype.hasOwnProperty.call(prototype, INITIALS) ? prototype[INITIALS] : undefined;
    const initials = own ?? new Map(prototype[INITIALS] ?? []);
    initials.set(String(propertyKey), value);
    prototype[INITIALS] = initials;
  };
}

/** 请求里没有该字段时的值：登记了初始值时取初始值，否则为 null。 */
export function absentValue(dto: new () => object, name: string): unknown {
  const initial = (dto.prototype as InitialPrototype)[INITIALS]?.get(name);
  return initial === undefined ? null : initial();
}

/** DTO 登记的字段（含父类，按声明顺序）。 */
export function dtoFields(dto: new () => object): readonly FieldMeta[] {
  return (dto.prototype as DtoPrototype)[FIELDS] ?? [];
}

/** 可选的组合校验（Java @AssertTrue）：返回文案表示不通过。 */
export interface SelfChecking {
  check(): string | null;
}

/** 执行字段校验与组合校验，失败时抛「请求参数不正确:文案」。 */
export function validateDto(instance: object): void {
  const errors = validateSync(instance, { forbidUnknownValues: false, stopAtFirstError: true });
  const first = errors[0];
  if (first) {
    const message = Object.values(first.constraints ?? {})[0] ?? '';
    throw invalidParam(message);
  }
  const checking = instance as Partial<SelfChecking>;
  if (typeof checking.check === 'function') {
    const message = checking.check();
    if (message !== null) {
      throw invalidParam(message);
    }
  }
}
