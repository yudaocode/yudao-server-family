import {
  AndClause,
  Magic,
  MagicMatch,
  MinShouldMatchClause,
  OrClause,
  type Clause,
} from './clause.js';
import { parseGoInt, parseMagicDetector } from './magic-detector.js';
import { parseMediaType } from './media-type.js';
import type { MimeType } from './mime-type.js';
import type { MimeTypes } from './mime-types.js';
import { parseXml } from './xml-parser.js';

/** 对应 MimeTypesReader.MinShouldMatchVal：只在 stop 时换成真正的 MinShouldMatchClause。 */
class MinShouldMatchVal implements Clause {
  constructor(readonly val: number) {}

  eval(): boolean {
    throw new Error('filetype: MinShouldMatchVal 只是占位，不能求值');
  }

  size(): number {
    return 0;
  }

  toString(): string {
    return `minShouldMatch ${this.val}`;
  }
}

/** 对应 MimeTypesReader.ClauseRecord。 */
class ClauseRecord {
  readonly subclauses: Clause[] = [];

  constructor(
    readonly parent: ClauseRecord | null,
    public clause: Clause | null,
  ) {}
}

/**
 * 对应 Tika 的 MimeTypesReader：把 tika-mimetypes.xml 读入 MimeTypes。
 * Java 用非命名空间感知的 SAX 解析，按 qName 处理 mime-type、alias、sub-class-of、glob、root-XML、magic、match 等元素；
 * 这里用同样的顺序处理，嵌套的 `<match>` 用 ClauseRecord 栈还原为 AndClause、OrClause、MinShouldMatchClause。
 */
export class MimeTypesReader {
  private type: MimeType | null = null;
  private priority = 0;
  private current: ClauseRecord | null = null;

  constructor(private readonly types: MimeTypes) {}

  /** 读取一份 mimetypes XML。 */
  read(xml: string): void {
    parseXml(xml, {
      startElement: (name, attrs) => this.startElement(name, attrs),
      endElement: (name) => this.endElement(name),
    });
  }

  /** 对应 ClauseRecord.stop：有子条件的 match 与子条件组成 And；子条件有多个时先组成 Or。 */
  private stop(rec: ClauseRecord): void {
    if (rec.clause instanceof MinShouldMatchVal) {
      const val = rec.clause.val;
      if (rec.subclauses.length === 0) throw new Error('filetype: clauses must be not null with size > 0');
      if (val > rec.subclauses.length) {
        throw new Error(`filetype: min (${val}) cannot be > clauses.size (${rec.subclauses.length})`);
      }
      if (val <= 0) throw new Error(`filetype: min cannot be <= 0: ${val}`);
      rec.clause = new MinShouldMatchClause(val, rec.subclauses);
    } else if (rec.subclauses.length > 0) {
      const sub = rec.subclauses.length === 1 ? rec.subclauses[0] : new OrClause(rec.subclauses);
      rec.clause = new AndClause([rec.clause as Clause, sub]);
    }
    if (rec.parent === null) throw new Error('filetype: match 不在 magic 内');
    rec.parent.subclauses.push(rec.clause as Clause);
    this.current = rec.parent;
  }

  private startElement(name: string, attrs: ReadonlyMap<string, string>): void {
    const attr = (key: string): string | null => attrs.get(key) ?? null;
    if (this.type === null) {
      if (name === 'mime-type') {
        const typeName = attr('type');
        const interpreted = attr('interpreted') === 'true';
        if (typeName === null) throw new Error('filetype: mime-type 缺少 type 属性');
        const t = this.types.forNameRegister(typeName);
        this.type = t;
        t.interpreted = interpreted;
      }
      return;
    }
    const type = this.type;
    switch (name) {
      case 'alias': {
        const v = attr('type');
        if (v === null) throw new Error('filetype: alias 缺少 type 属性');
        const alias = parseMediaType(v);
        if (alias === null) throw new Error(`filetype: alias 非法: ${v}`);
        this.types.registry.addAlias(type.type, alias);
        break;
      }
      case 'sub-class-of': {
        const v = attr('type');
        if (v === null) throw new Error('filetype: sub-class-of 缺少 type 属性');
        const parent = parseMediaType(v);
        if (parent === null) throw new Error(`filetype: sub-class-of 非法: ${v}`);
        this.types.registry.addSuperType(type.type, parent);
        break;
      }
      case 'glob': {
        const pattern = attr('pattern');
        if (pattern !== null) {
          const isRegex = attr('isregex')?.toLowerCase() === 'true';
          this.types.patterns.add(pattern, isRegex, type);
        }
        break;
      }
      case 'root-XML':
        type.addRootXml(attr('namespaceURI') ?? '', attr('localName') ?? '');
        break;
      case 'match': {
        const min = attr('minShouldMatch');
        if (min !== null) {
          this.current = new ClauseRecord(this.current, new MinShouldMatchVal(Number(parseGoInt(min, 10, 32))));
          return;
        }
        const kind = attr('type') ?? 'string';
        const offset = attr('offset');
        const value = attr('value');
        const mask = attr('mask');
        const detector = parseMagicDetector(type.type, kind, offset, value, mask);
        this.current = new ClauseRecord(
          this.current,
          new MagicMatch(type.type, kind, offset, value, mask, detector),
        );
        break;
      }
      case 'magic': {
        this.priority = 50;
        const v = attr('priority');
        if (v !== null && v.length > 0) this.priority = Number(parseGoInt(v, 10, 32));
        this.current = new ClauseRecord(this.current, null);
        break;
      }
    }
  }

  private endElement(name: string): void {
    if (this.type === null) return;
    switch (name) {
      case 'mime-type':
        this.type = null;
        break;
      case 'match':
        this.stop(this.current as ClauseRecord);
        break;
      case 'magic':
        for (const c of (this.current as ClauseRecord).subclauses) {
          this.type.addMagic(new Magic(this.type, this.priority, c));
        }
        this.current = null;
        break;
    }
  }
}
