import {
  MEDIA_TYPE_APPLICATION_XML,
  MEDIA_TYPE_APPLICATION_ZIP,
  MEDIA_TYPE_EMPTY,
  MEDIA_TYPE_OCTET_STREAM,
  MEDIA_TYPE_TEXT_PLAIN,
  newMediaTypeWithParams,
  type MediaType,
} from './media-type.js';

/** 防御继承环：Java 遇到环会栈溢出，这里按不是特化关系处理。 */
const MAX_SUPER_TYPE_DEPTH = 256;

/**
 * 对应 Tika 的 MediaTypeRegistry：记录别名与「子类 -> 父类」继承关系。
 * 键都是规范化后的类型字符串（含参数），与 Java 里以 MediaType 做键等价。
 */
export class MediaTypeRegistry {
  readonly registry = new Map<string, MediaType>();
  readonly inheritance = new Map<string, MediaType>();

  addType(t: MediaType): void {
    this.registry.set(t.str, t);
  }

  /** 把 alias 登记为 t 的别名。 */
  addAlias(t: MediaType, alias: MediaType): void {
    this.registry.set(alias.str, t);
  }

  addSuperType(t: MediaType, supertype: MediaType): void {
    this.inheritance.set(t.str, supertype);
  }

  /** 把别名换成规范类型，保留参数。 */
  normalize(t: MediaType): MediaType {
    const canonical = this.registry.get(t.baseType().str);
    if (canonical === undefined) return t;
    if (t.hasParameters()) return newMediaTypeWithParams(canonical, t.params);
    return canonical;
  }

  /** 对应 isSpecializationOf(a, b)：a 是 b 的真子类型。 */
  isSpecializationOf(a: MediaType, b: MediaType): boolean {
    return this.isInstanceOfDepth(this.getSupertype(a), b, 0);
  }

  private isInstanceOfDepth(a: MediaType | null, b: MediaType, depth: number): boolean {
    if (a === null || depth > MAX_SUPER_TYPE_DEPTH) return false;
    return a.equals(b) || this.isInstanceOfDepth(this.getSupertype(a), b, depth + 1);
  }

  /**
   * 对应 getSupertype：先查显式继承，再按参数、+xml、+zip、text/*、*empty* 的隐式规则，
   * 最后都归到 application/octet-stream。
   */
  getSupertype(t: MediaType): MediaType | null {
    const sup = this.inheritance.get(t.str);
    if (sup !== undefined) return sup;
    if (t.hasParameters()) return t.baseType();
    if (t.subtype().endsWith('+xml')) return MEDIA_TYPE_APPLICATION_XML;
    if (t.subtype().endsWith('+zip')) return MEDIA_TYPE_APPLICATION_ZIP;
    if (t.typeName() === 'text' && !MEDIA_TYPE_TEXT_PLAIN.equals(t)) return MEDIA_TYPE_TEXT_PLAIN;
    if (t.typeName().includes('empty') && !MEDIA_TYPE_EMPTY.equals(t)) return MEDIA_TYPE_EMPTY;
    if (!MEDIA_TYPE_OCTET_STREAM.equals(t)) return MEDIA_TYPE_OCTET_STREAM;
    return null;
  }
}
