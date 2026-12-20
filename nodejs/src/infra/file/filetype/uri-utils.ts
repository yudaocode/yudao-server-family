import { isIPv6 } from 'node:net';

// 本文件移植 java.net.URI（JDK 17，RFC 2396 + RFC 2732 变体）的解析，只保留 Tika 用到的结果：
// MimeTypes.detect 会先 `new URI(resourceName)`，成功时取 scheme 与解码后的 path 的最后一段作为文件名，
// 失败（URISyntaxException）时直接用原字符串。因此「含空格、反斜杠、%、# 的名字」的行为与普通路径不同。
// 输入按 UTF-16 码元处理，JS 字符串天然就是。

/** 一次成功解析的结果。 */
export interface UriResult {
  /** 没有 scheme 时为 null。 */
  scheme: string | null;
  /** 已按 UTF-8 解码的 path（getPath）；不透明 URI（如 `a:b.png`）没有 path，为 null。 */
  path: string | null;
}

const URI_MARK = "-_.!~*'()";
const URI_RESERVED = ';/?:@&=+$,[]';
const URI_DASH_DOT = '-.';
const URI_PCHAR = ':@&=+$,';
const URI_USER_INFO = ';:&=+$,';
const URI_REG_NAME = '$,;:@&=+';
const URI_SERVER_ONLY = ':@[]';

/** 一个字符集：基础字符串，加上是否允许 %XX 转义与非 ASCII 的「other」字符。 */
interface UriCharSet {
  readonly chars: string;
  readonly escaped: boolean;
}

const URI_SET_URIC: UriCharSet = { chars: URI_RESERVED + URI_MARK, escaped: true };
const URI_SET_PATH: UriCharSet = { chars: `${URI_PCHAR}${URI_MARK};/`, escaped: true };
const URI_SET_REG_NAME: UriCharSet = { chars: URI_REG_NAME + URI_MARK, escaped: true };
const URI_SET_SERVER: UriCharSet = {
  chars: URI_USER_INFO + URI_MARK + URI_DASH_DOT + URI_SERVER_ONLY,
  escaped: true,
};
/** 带 `]` 的 IPv6 字面量允许 `%` 作为 scope id 的分隔符。 */
const URI_SET_SERVER_PERCENT: UriCharSet = { chars: `${URI_SET_SERVER.chars}%`, escaped: true };
const URI_SCHEME_EXTRA = '+-.';

function isAsciiAlphaNum(c: number): boolean {
  return (c >= 0x30 && c <= 0x39) || (c >= 0x61 && c <= 0x7a) || (c >= 0x41 && c <= 0x5a);
}

function isHexUnit(c: number): boolean {
  return (c >= 0x30 && c <= 0x39) || (c >= 0x61 && c <= 0x66) || (c >= 0x41 && c <= 0x46);
}

function setMatches(set: UriCharSet, c: number): boolean {
  return c < 128 && (isAsciiAlphaNum(c) || set.chars.includes(String.fromCharCode(c)));
}

/** UTF-16 码元数组转字符串（分块，避免展开过长数组）。 */
function unitsToString(units: readonly number[]): string {
  let out = '';
  for (let i = 0; i < units.length; i += 4096) out += String.fromCharCode(...units.slice(i, i + 4096));
  return out;
}

const SPACE_CHAR = /^[\p{Zs}\p{Zl}\p{Zp}]$/u;

function isJavaSpaceChar(c: number): boolean {
  return SPACE_CHAR.test(String.fromCharCode(c));
}

function isIsoControl(c: number): boolean {
  return c <= 0x1f || (c >= 0x7f && c <= 0x9f);
}

/** 对应 java.net.URI.Parser，输入按 UTF-16 码元处理。 */
class UriParser {
  readonly input: number[];

  constructor(s: string) {
    this.input = Array.from({ length: s.length }, (_, i) => s.charCodeAt(i));
  }

  private at(start: number, end: number, c: string): boolean {
    return start < end && this.input[start] === c.charCodeAt(0);
  }

  /** 对应 Parser.scanEscape：返回转义序列结束位置；`%` 后不是两位十六进制时 URI 非法（null）。 */
  private scanEscape(start: number, n: number, first: number): number | null {
    if (first === 0x25) {
      if (start + 3 <= n && isHexUnit(this.input[start + 1]) && isHexUnit(this.input[start + 2])) return start + 3;
      return null;
    }
    if (first > 128 && !isJavaSpaceChar(first) && !isIsoControl(first)) return start + 1;
    return start;
  }

  /** 对应 Parser.scan(start, n, lowMask, highMask)：返回第一个不属于字符集的位置；遇到非法转义返回 null。 */
  private scanSet(start: number, n: number, set: UriCharSet): number | null {
    let i = start;
    while (i < n) {
      const c = this.input[i];
      if (setMatches(set, c)) {
        i++;
        continue;
      }
      if (set.escaped) {
        const q = this.scanEscape(i, n, c);
        if (q === null) return null;
        if (q > i) {
          i = q;
          continue;
        }
      }
      break;
    }
    return i;
  }

  /** 对应 Parser.checkChars：区间内全部字符属于字符集。 */
  private checkChars(start: number, end: number, set: UriCharSet): boolean {
    const q = this.scanSet(start, end, set);
    return q !== null && q >= end;
  }

  /** 对应 Parser.scan(start, end, stop)：扫到 stop 中任一字符或结尾。 */
  private scanStop(start: number, end: number, stop: string): number {
    let i = start;
    while (i < end) {
      const c = this.input[i];
      if (c < 128 && stop.includes(String.fromCharCode(c))) break;
      i++;
    }
    return i;
  }

  /** 对应 `new URI(s)`，成功返回解析结果；URISyntaxException 的情形返回 null。 */
  parse(): UriResult | null {
    const n = this.input.length;
    const res: UriResult = { scheme: null, path: null };

    // scan(0, n, "/?#", ":")：先遇到 / ? # 返回 -1，遇到 : 停下
    let colon = 0;
    while (colon < n) {
      const c = this.input[colon];
      if (c === 0x2f || c === 0x3f || c === 0x23) {
        colon = -1;
        break;
      }
      if (c === 0x3a) break;
      colon++;
    }
    let pos: number;
    if (colon >= 0 && this.at(colon, n, ':')) {
      if (colon === 0) return null;
      const first = this.input[0];
      if (!((first >= 0x61 && first <= 0x7a) || (first >= 0x41 && first <= 0x5a))) return null;
      for (let i = 1; i < colon; i++) {
        const c = this.input[i];
        if (!isAsciiAlphaNum(c) && !(c < 128 && URI_SCHEME_EXTRA.includes(String.fromCharCode(c)))) return null;
      }
      res.scheme = unitsToString(this.input.slice(0, colon));
      pos = colon + 1;
      if (this.at(pos, n, '/')) {
        const next = this.parseHierarchical(pos, n, res);
        if (next === null) return null;
        pos = next;
      } else {
        // 不透明 URI：scheme-specific part 必须非空，且没有 path
        const q = this.scanStop(pos, n, '#');
        if (q <= pos || !this.checkChars(pos, q, URI_SET_URIC)) return null;
        pos = q;
      }
    } else {
      const next = this.parseHierarchical(0, n, res);
      if (next === null) return null;
      pos = next;
    }
    if (this.at(pos, n, '#')) {
      if (!this.checkChars(pos + 1, n, URI_SET_URIC)) return null;
      pos = n;
    }
    if (pos < n) return null;
    return res;
  }

  /** 对应 Parser.parseHierarchical：`[//authority]path[?query]`，失败返回 null。 */
  private parseHierarchical(start: number, n: number, res: UriResult): number | null {
    let pos = start;
    if (this.at(pos, n, '/') && this.at(pos + 1, n, '/')) {
      pos += 2;
      const q = this.scanStop(pos, n, '/?#');
      if (q > pos) {
        if (!this.parseAuthority(pos, q)) return null;
        pos = q;
      } else if (q >= n) {
        // 允许空 authority 后跟非空 path、query 或 fragment；到末尾仍为空则非法
        return null;
      }
    }
    let q = this.scanStop(pos, n, '?#');
    if (!this.checkChars(pos, q, URI_SET_PATH)) return null;
    res.path = decodeUriPath(this.input.slice(pos, q));
    pos = q;
    if (this.at(pos, n, '?')) {
      pos++;
      q = this.scanStop(pos, n, '#');
      if (!this.checkChars(pos, q, URI_SET_URIC)) return null;
      pos = q;
    }
    return pos;
  }

  /**
   * 对应 Parser.parseAuthority：authority 既可以是 server 也可以是 registry 形式，
   * 只要字符合法且（含 `[` 时）IPv6 字面量正确即可。
   */
  private parseAuthority(start: number, n: number): boolean {
    let serverSet = URI_SET_SERVER;
    for (let i = start; i < n; i++) {
      if (this.input[i] === 0x5d) {
        serverSet = URI_SET_SERVER_PERCENT;
        break;
      }
    }
    const serverChars = this.scanSet(start, n, serverSet) === n;
    const regChars = this.scanSet(start, n, URI_SET_REG_NAME) === n;
    if (regChars) return true;
    if (!serverChars) return false;
    return validBracketServer(unitsToString(this.input.slice(start, n)));
  }
}

/** 校验含 IPv6 字面量的 server 形式：`[userinfo@][ipv6][:port]`。 */
function validBracketServer(input: string): boolean {
  let auth = input;
  const at = auth.lastIndexOf('@');
  if (at >= 0) auth = auth.slice(at + 1);
  if (!auth.startsWith('[')) return false;
  const end = auth.indexOf(']');
  if (end < 2) return false;
  let host = auth.slice(1, end);
  const pct = host.indexOf('%');
  if (pct >= 0) {
    if (pct + 1 === host.length) return false;
    host = host.slice(0, pct);
  }
  if (!isIPv6(host)) return false;
  const rest = auth.slice(end + 1);
  if (rest === '') return true;
  if (rest[0] !== ':') return false;
  return /^[0-9]*$/.test(rest.slice(1));
}

const UTF8_DECODER = new TextDecoder('utf-8', { ignoreBOM: true });

/** 对应 URI.decode：把连续的 %XX 按 UTF-8 解码，非法序列换成 U+FFFD。 */
function decodeUriPath(units: readonly number[]): string {
  const s = unitsToString(units);
  if (!s.includes('%')) return s;
  let out = '';
  for (let i = 0; i < s.length; ) {
    if (s[i] !== '%') {
      out += s[i];
      i++;
      continue;
    }
    const raw: number[] = [];
    while (i + 2 < s.length && s[i] === '%') {
      raw.push(parseInt(s.slice(i + 1, i + 3), 16));
      i += 3;
    }
    if (raw.length === 0) {
      out += s[i];
      i++;
      continue;
    }
    out += UTF8_DECODER.decode(Uint8Array.from(raw));
  }
  return out;
}

/** 对应 `new URI(s)`：成功返回解析结果；URISyntaxException 的情形返回 null。 */
export function parseUri(s: string): UriResult | null {
  return new UriParser(s).parse();
}
