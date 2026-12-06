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
import { registerDecorator, type ValidationArguments, validateSync } from 'class-validator';

import { invalidParam } from '../exception/service-exception.js';
import { type FieldKind } from './json-decode.js';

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
