/** Java 正则 \s 的字符集合（比 JS 的 \s 窄，且含 \x0B），以正则源码片段表示，用在字符类里。 */
export const JAVA_WHITESPACE = String.raw` \t\n\x0B\f\r`;

/** MediaType.VALID_CHARS。Java 源码里的 `\c\(` 是控制字符转义（0x1C），其余字符与 RFC 2045 的 token 排除集一致。 */
const VALID_CHARS = String.raw`([^\x1c()<>@,;:\\"/\[\]?=` + JAVA_WHITESPACE + `]+)`;
const WS = `[${JAVA_WHITESPACE}]*`;

/** MediaType.PATTERN：`(?s)\A ws* type ws* / ws* subtype ws* (\z|;.*)\z`。 */
const MEDIA_TYPE_PATTERN = new RegExp(`^${WS}${VALID_CHARS}${WS}/${WS}${VALID_CHARS}${WS}($|;.*)$`, 'su');
/**
 * CHARSET_FIRST_PATTERN（TIKA-350：charset 参数写在最前）。注意 Java 源码里的 `[^\c;\s]`
 * 中 `\c;` 是控制字符 `{`，并不排除分号，这里按实际语义还原。
 */
const MEDIA_TYPE_CHARSET_FIRST_PATTERN = new RegExp(
  `^${WS}(charset${WS}=${WS}[^{${JAVA_WHITESPACE}]+)${WS};${WS}${VALID_CHARS}${WS}/${WS}${VALID_CHARS}${WS}$`,
  'isu',
);

const NO_PARAMS: ReadonlyMap<string, string> = new Map();

/** Java String.trim：去掉两端码点不大于空格的字符。 */
export function javaTrim(s: string): string {
  let start = 0;
  let end = s.length;
  while (start < end && s.charCodeAt(start) <= 0x20) start++;
  while (end > start && s.charCodeAt(end - 1) <= 0x20) end--;
  return s.slice(start, end);
}

/** 需要加引号的参数值字符，对应 MediaType.toString 里的 isTSpecial 与空白判断。 */
const QUOTE_TRIGGER = '()<>@,;:\\"/[]?= \t\n\x0B\f\r';
const QUOTE_ESCAPE = '()<>@,;:\\"/[]?=';

/** 对应 Tika 的 org.apache.tika.mime.MediaType：小写的 type/subtype 加按键排序的参数，相等与排序都按规范化后的字符串。 */
export class MediaType {
  constructor(
    readonly str: string,
    readonly slash: number,
    readonly semicolon: number,
    readonly params: ReadonlyMap<string, string> = NO_PARAMS,
  ) {}

  toString(): string {
    return this.str;
  }

  typeName(): string {
    return this.str.slice(0, this.slash);
  }

  subtype(): string {
    return this.str.slice(this.slash + 1, this.semicolon);
  }

  hasParameters(): boolean {
    return this.params.size > 0;
  }

  /** 对应 getBaseType：去掉参数。 */
  baseType(): MediaType {
    if (this.params.size === 0) return this;
    const base = parseMediaType(this.str.slice(0, this.semicolon));
    if (base === null) throw new Error(`filetype: 无法解析基础类型 ${this.str}`);
    return base;
  }

  equals(other: MediaType | null): boolean {
    return other !== null && this.str === other.str;
  }
}

/** 对应 MediaType(String, String, Map)：类型名、子类型名去空白并转小写，参数按键排序。 */
export function newMediaType(type: string, subtype: string, params: ReadonlyMap<string, string> | null): MediaType {
  const typ = javaTrim(type).toLowerCase();
  const sub = javaTrim(subtype).toLowerCase();
  const slash = typ.length;
  const semicolon = typ.length + 1 + sub.length;
  if (params === null || params.size === 0) {
    return new MediaType(`${typ}/${sub}`, slash, semicolon);
  }
  const sorted = new Map<string, string>();
  for (const [k, v] of params) sorted.set(javaTrim(k).toLowerCase(), v);
  const keys = [...sorted.keys()].sort();
  let out = `${typ}/${sub}`;
  for (const k of keys) {
    out += `; ${k}=`;
    const v = sorted.get(k) as string;
    if ([...v].some((c) => QUOTE_TRIGGER.includes(c))) {
      out += '"';
      for (const c of v) {
        if (QUOTE_ESCAPE.includes(c)) out += '\\';
        out += c;
      }
      out += '"';
    } else {
      out += v;
    }
  }
  return new MediaType(out, slash, semicolon, sorted);
}

function unionParams(a: ReadonlyMap<string, string>, b: ReadonlyMap<string, string>): ReadonlyMap<string, string> {
  if (a.size === 0) return b;
  if (b.size === 0) return a;
  const u = new Map(a);
  for (const [k, v] of b) u.set(k, v);
  return u;
}

/** 对应 MediaType(MediaType, Map)：在已有类型上并入参数，同名参数以新值为准。 */
export function newMediaTypeWithParams(t: MediaType, params: ReadonlyMap<string, string>): MediaType {
  return newMediaType(t.typeName(), t.subtype(), unionParams(t.params, params));
}

function isSimpleMediaName(name: string): boolean {
  for (let i = 0; i < name.length; i++) {
    const c = name.charCodeAt(i);
    const ok =
      c === 0x2d || c === 0x2b || c === 0x2e || c === 0x5f || (c >= 0x30 && c <= 0x39) || (c >= 0x61 && c <= 0x7a);
    if (!ok) return false;
  }
  return name.length > 0;
}

/** 对应 MediaType.parse：无法解析时返回 null。 */
export function parseMediaType(s: string): MediaType | null {
  const slash = s.indexOf('/');
  if (slash === -1) return null;
  if (isSimpleMediaName(s.slice(0, slash)) && isSimpleMediaName(s.slice(slash + 1))) {
    return new MediaType(s, slash, s.length);
  }
  let m = MEDIA_TYPE_PATTERN.exec(s);
  if (m !== null) {
    return newMediaType(m[1], m[2], parseMediaTypeParameters(m[3]));
  }
  m = MEDIA_TYPE_CHARSET_FIRST_PATTERN.exec(s);
  if (m !== null) {
    return newMediaType(m[2], m[3], parseMediaTypeParameters(m[1]));
  }
  return null;
}

/** 对应 MediaType.parseParameters：把 `; k1=v1; k2=v2` 拆成键值对，与 Java 一样不完整处理带引号的分号和等号。 */
function parseMediaTypeParameters(input: string): ReadonlyMap<string, string> | null {
  if (input === '') return null;
  const params = new Map<string, string>();
  let s = input;
  while (s.length > 0) {
    let key = s;
    let value = '';
    const semi = s.indexOf(';');
    if (semi !== -1) {
      key = s.slice(0, semi);
      s = s.slice(semi + 1);
    } else {
      s = '';
    }
    const eq = key.indexOf('=');
    if (eq !== -1) {
      value = key.slice(eq + 1);
      key = key.slice(0, eq);
    }
    key = javaTrim(key);
    if (key.length > 0) {
      params.set(key, unquoteMediaTypeValue(javaTrim(value)));
    }
  }
  return params;
}

function unquoteMediaTypeValue(input: string): string {
  let s = input;
  while (s.startsWith('"') || s.startsWith("'")) s = s.slice(1);
  while (s.endsWith('"') || s.endsWith("'")) s = s.slice(0, -1);
  return s;
}

function mustSimpleMediaType(s: string): MediaType {
  const t = parseMediaType(s);
  if (t === null) throw new Error(`filetype: invalid media type ${s}`);
  return t;
}

export const MEDIA_TYPE_OCTET_STREAM = mustSimpleMediaType('application/octet-stream');
export const MEDIA_TYPE_EMPTY = mustSimpleMediaType('application/x-empty');
export const MEDIA_TYPE_TEXT_PLAIN = mustSimpleMediaType('text/plain');
export const MEDIA_TYPE_TEXT_HTML = mustSimpleMediaType('text/html');
export const MEDIA_TYPE_APPLICATION_XML = mustSimpleMediaType('application/xml');
export const MEDIA_TYPE_APPLICATION_ZIP = mustSimpleMediaType('application/zip');
