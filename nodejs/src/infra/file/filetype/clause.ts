import type { MagicDetector } from './magic-detector.js';
import { MEDIA_TYPE_OCTET_STREAM, type MediaType } from './media-type.js';
import type { MimeType } from './mime-type.js';

/** 对应 Tika 的 Clause：对文件头部字节求值的匹配条件。 */
export interface Clause {
  eval(data: Uint8Array): boolean;
  size(): number;
  toString(): string;
}

/** 对应 Tika 的 Magic：某个类型的一条 magic 规则，带优先级。 */
export class Magic {
  readonly str: string;

  constructor(
    readonly type: MimeType,
    readonly priority: number,
    readonly clause: Clause,
  ) {
    this.str = `[${priority}/${clause.toString()}]`;
  }

  eval(data: Uint8Array): boolean {
    return this.clause.eval(data);
  }

  size(): number {
    return this.clause.size();
  }
}

/** 按 Java String.compareTo 的规则（UTF-16 码元字典序）比较；JS 字符串本身就是 UTF-16。 */
export function javaCompareStrings(a: string, b: string): number {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const d = a.charCodeAt(i) - b.charCodeAt(i);
    if (d !== 0) return d;
  }
  return a.length - b.length;
}

/** 对应 Magic.compareTo：优先级高的在前，其次长度大的在前，再按类型名、描述串倒序。 */
export function compareMagic(a: Magic, o: Magic): number {
  let diff = o.priority - a.priority;
  if (diff === 0) diff = o.size() - a.size();
  if (diff === 0) diff = javaCompareStrings(o.type.name(), a.type.name());
  if (diff === 0) diff = javaCompareStrings(o.str, a.str);
  return diff;
}

function nullable(s: string | null): string {
  return s === null ? 'null' : s;
}

/** 对应 Tika 的 MagicMatch：一条 `<match>`，由 MagicDetector 求值。 */
export class MagicMatch implements Clause {
  constructor(
    readonly mediaType: MediaType,
    readonly kind: string,
    readonly offset: string | null,
    readonly value: string | null,
    readonly mask: string | null,
    readonly detector: MagicDetector,
  ) {}

  /**
   * 对应 MagicMatch.eval：detector 命中时返回的是这条 magic 自己的类型，Java 用 `!= MediaType.OCTET_STREAM`
   * 判断是否命中，所以类型本身就是 application/octet-stream 的 magic（如 host16 0x1F1F）永远不会命中。
   */
  eval(data: Uint8Array): boolean {
    return this.detector.matches(data) && !this.mediaType.equals(MEDIA_TYPE_OCTET_STREAM);
  }

  size(): number {
    return this.detector.getLength();
  }

  toString(): string {
    return `${this.mediaType.toString()} ${this.kind} ${nullable(this.offset)} ${nullable(this.value)} ${nullable(this.mask)}`;
  }
}

/** Java List/Arrays 的 toString：`[a, b]`。 */
function joinClauses(cs: readonly Clause[]): string {
  return `[${cs.map((c) => c.toString()).join(', ')}]`;
}

/** 对应 AndClause：全部满足。 */
export class AndClause implements Clause {
  constructor(readonly clauses: readonly Clause[]) {}

  eval(data: Uint8Array): boolean {
    return this.clauses.every((c) => c.eval(data));
  }

  size(): number {
    return this.clauses.reduce((sum, c) => sum + c.size(), 0);
  }

  toString(): string {
    return `and${joinClauses(this.clauses)}`;
  }
}

/** 对应 OrClause：任一满足。 */
export class OrClause implements Clause {
  constructor(readonly clauses: readonly Clause[]) {}

  eval(data: Uint8Array): boolean {
    return this.clauses.some((c) => c.eval(data));
  }

  size(): number {
    return this.clauses.reduce((max, c) => Math.max(max, c.size()), 0);
  }

  toString(): string {
    return `or${joinClauses(this.clauses)}`;
  }
}

/** 对应 MinShouldMatchClause：至少 min 条满足。 */
export class MinShouldMatchClause implements Clause {
  constructor(
    readonly min: number,
    readonly clauses: readonly Clause[],
  ) {}

  eval(data: Uint8Array): boolean {
    let matches = 0;
    for (const c of this.clauses) {
      if (c.eval(data)) {
        matches++;
        if (matches >= this.min) return true;
      }
    }
    return false;
  }

  size(): number {
    return this.clauses.reduce((max, c) => Math.max(max, c.size()), 0);
  }

  toString(): string {
    return `minShouldMatch (min: ${this.min}) ${joinClauses(this.clauses)}`;
  }
}
