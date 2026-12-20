import { javaCompareStrings } from './clause.js';
import { compileJavaRegex } from './regex-utils.js';
import type { MimeType } from './mime-type.js';
import type { MediaTypeRegistry } from './registry.js';

/** 一条复杂 glob：key 是 Java 正则文本（用于排序与冲突判断），re 是它的 JS 等价物。 */
export interface GlobEntry {
  readonly key: string;
  readonly re: RegExp;
  type: MimeType;
}

/** 与 Go 的 math.MaxInt32 一致：尚无扩展名时的最小长度。 */
const MAX_INT32 = 0x7fffffff;

/**
 * 对应 Tika 的 Patterns：按文件名识别类型。匹配顺序是整名精确匹配、`*.ext` 扩展名（最长优先）、
 * 复杂 glob/正则（按长度降序）。
 */
export class Patterns {
  readonly names = new Map<string, MimeType>();
  readonly extensions = new Map<string, MimeType>();
  readonly globs = new Map<string, GlobEntry>();
  /** 对应 Java 的 TreeMap<String, MimeType>(LengthComparator)，在载入结束后排序一次。 */
  sortedGlobs: GlobEntry[] = [];
  minExtLen = MAX_INT32;
  maxExtLen = 0;

  constructor(private readonly registry: MediaTypeRegistry) {}

  /**
   * 对应 Patterns.add：isJavaRegex 为真时按正则登记；否则无通配符的是文件名，形如 `*.ext` 的是扩展名，
   * 其它通配符先编译成正则。同名冲突时更具体（子类型）的覆盖父类型，无法判断时报错。
   */
  add(pattern: string, isJavaRegex: boolean, t: MimeType): void {
    if (isJavaRegex) {
      this.addGlob(pattern, t);
      return;
    }
    if (!/[*?[]/.test(pattern)) {
      this.addName(pattern, t);
      return;
    }
    if (pattern.startsWith('*') && !/[*?[]/.test(pattern.slice(1))) {
      const ext = pattern.slice(1);
      this.addExtension(ext, t);
      t.addExtension(ext);
      return;
    }
    this.addGlob(compileGlob(pattern), t);
  }

  private replaceable(previous: MimeType | undefined, t: MimeType): { replace: boolean; ignore: boolean } {
    if (previous === undefined || this.registry.isSpecializationOf(previous.type, t.type)) {
      return { replace: true, ignore: false };
    }
    if (previous === t || this.registry.isSpecializationOf(t.type, previous.type)) {
      return { replace: false, ignore: true };
    }
    return { replace: false, ignore: false };
  }

  private addName(name: string, t: MimeType): void {
    const { replace, ignore } = this.replaceable(this.names.get(name), t);
    if (replace) this.names.set(name, t);
    else if (!ignore) throw new Error(`filetype: Conflicting name pattern: ${name}`);
  }

  private addExtension(ext: string, t: MimeType): void {
    const { replace, ignore } = this.replaceable(this.extensions.get(ext), t);
    if (replace) {
      this.extensions.set(ext, t);
      // JS 字符串长度本身就是 UTF-16 码元数，对应 Java String.length
      this.minExtLen = Math.min(this.minExtLen, ext.length);
      this.maxExtLen = Math.max(this.maxExtLen, ext.length);
    } else if (!ignore) {
      throw new Error(`filetype: Conflicting extension pattern: ${ext}`);
    }
  }

  private addGlob(glob: string, t: MimeType): void {
    const existing = this.globs.get(glob);
    const { replace, ignore } = this.replaceable(existing?.type, t);
    if (replace) {
      if (existing !== undefined) {
        existing.type = t;
        return;
      }
      this.globs.set(glob, { key: glob, re: compileJavaRegex(glob, true), type: t });
    } else if (!ignore) {
      throw new Error(`filetype: Conflicting glob pattern: ${glob}`);
    }
  }

  /** 在全部登记完成后固定 glob 的匹配顺序：键更长的在前，等长按字典序。 */
  finish(): void {
    this.sortedGlobs = [...this.globs.values()].sort((a, b) => {
      const d = b.key.length - a.key.length;
      return d !== 0 ? d : javaCompareStrings(a.key, b.key);
    });
  }

  /** 对应 Patterns.matches：没有匹配返回 null。 */
  matches(name: string): MimeType | null {
    const byName = this.names.get(name);
    if (byName !== undefined) return byName;
    const maxLen = Math.min(this.maxExtLen, name.length);
    for (let n = maxLen; n >= this.minExtLen; n--) {
      const byExt = this.extensions.get(name.slice(name.length - n));
      if (byExt !== undefined) return byExt;
    }
    for (const e of this.sortedGlobs) {
      if (e.re.test(name)) return e.type;
    }
    return null;
  }
}

/** 对应 Patterns.compile：通配符转 Java 正则，`?` 是任意单字符，`*` 是任意串，正则元字符转义，首尾加 \A \z。 */
export function compileGlob(glob: string): string {
  let out = String.raw`\A`;
  for (const ch of glob) {
    if (ch === '?') out += '.';
    else if (ch === '*') out += '.*';
    else if (String.raw`\[]^.-$+(){}|`.includes(ch)) out += `\\${ch}`;
    else out += ch;
  }
  return out + String.raw`\z`;
}
