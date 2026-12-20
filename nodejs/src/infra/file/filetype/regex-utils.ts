import { JAVA_WHITESPACE } from './media-type.js';

// 本文件把 tika-mimetypes.xml 里出现的 Java 正则翻译成 JS（u 模式）语法。
// 只覆盖这份 XML 与 glob 编译会用到的构造：字符类、分组、量词、`(?s)` `(?i)`、`\xHH` `\uHHHH`、`\s` `\d` `\b`。
// 遇到不翻译的构造（反向引用、环视、占有量词）抛出 UnsupportedRegexError，由调用方走手写的等价匹配。
// JS 的 `.`、`\s`、`\b`、`$`、大小写折叠都与 Java 不同，这里一律改写成与 Java 一致的显式写法。

/** 不支持翻译的 Java 正则构造。 */
export class UnsupportedRegexError extends Error {
  constructor() {
    super('filetype: 不支持翻译的 Java 正则构造');
    this.name = 'UnsupportedRegexError';
  }
}

/** Java 非 DOTALL 时 `.` 的含义：排除 \n、\r、\u0085 以及 U+2028、U+2029 五种行终止符。 */
const JAVA_DOT_CLASS = String.raw`[^\n\r\x85\u2028\u2029]`;

/** 「下一个字符不是 Java 单词字符（字母、数字、下划线，Latin-1 范围含带音符的字母），或已到末尾」。 */
const JAVA_NON_WORD_OR_END = String.raw`(?:$|[^0-9A-Za-z_\xAA\xB5\xBA\xC0-\xD6\xD8-\xF6\xF8-\xFF])`;

const JAVA_REPEAT_PATTERN = /^\{(\d+)(,(\d*))?\}/;

/** u 模式下可以用反斜杠转义的语法字符。 */
const SYNTAX_CHARS = '^$\\.*+?()[]{}|/';

function isAsciiLetterOrDigit(c: number): boolean {
  return (c >= 0x30 && c <= 0x39) || (c >= 0x61 && c <= 0x7a) || (c >= 0x41 && c <= 0x5a);
}

/** 字符类外的字面字符：语法字符加反斜杠，其余原样（u 模式不允许 `\-` 这类多余转义）。 */
function literalOutside(ch: string): string {
  return SYNTAX_CHARS.includes(ch) ? `\\${ch}` : ch;
}

/** 字符类内的字面字符：只有 `-` 与语法字符需要反斜杠。 */
function literalInClass(ch: string): string {
  return SYNTAX_CHARS.includes(ch) || ch === '-' ? `\\${ch}` : ch;
}

export interface TranslatedRegex {
  source: string;
  flags: string;
}

/** 把 Java 正则翻译为 JS 正则源码与标志，语义保持一致（匹配与否）。 */
export function translateJavaRegex(pattern: string): TranslatedRegex {
  const rs = Array.from(pattern);
  let out = '';
  let dotAll = false;
  let ignoreCase = false;
  let inClass = false;
  let atomStart = -1;
  const groups: number[] = [];

  // 读取 \x、\u 的十六进制转义，返回十六进制文本与新下标
  const hexEscape = (i: number, digits: number): [string, number] => {
    if (i + digits >= rs.length) throw new Error(`filetype: 十六进制转义不完整: ${pattern}`);
    const h = rs.slice(i + 1, i + 1 + digits).join('');
    if (!/^[0-9a-fA-F]+$/.test(h)) throw new Error(`filetype: 十六进制转义非法: ${pattern}`);
    return [h, i + digits];
  };

  for (let i = 0; i < rs.length; i++) {
    const c = rs[i];
    if (inClass) {
      switch (c) {
        case '\\': {
          if (i + 1 >= rs.length) throw new Error(`filetype: 正则以反斜杠结尾: ${pattern}`);
          i++;
          const n = rs[i];
          const code = n.codePointAt(0) as number;
          if (n === 'x') {
            const [h, ni] = hexEscape(i, 2);
            out += `\\x${h}`;
            i = ni;
          } else if (n === 'u') {
            const [h, ni] = hexEscape(i, 4);
            out += `\\u${h}`;
            i = ni;
          } else if (n === 's') {
            out += JAVA_WHITESPACE;
          } else if ('dDwWnrtf'.includes(n)) {
            out += `\\${n}`;
          } else if (code < 0x80 && !isAsciiLetterOrDigit(code)) {
            out += literalInClass(n);
          } else {
            throw new UnsupportedRegexError();
          }
          break;
        }
        case ']':
          inClass = false;
          out += ']';
          break;
        case '[':
          throw new UnsupportedRegexError();
        case '&':
          if (i + 1 < rs.length && rs[i + 1] === '&') throw new UnsupportedRegexError();
          out += '&';
          break;
        default:
          out += c;
      }
      continue;
    }

    switch (c) {
      case '\\': {
        if (i + 1 >= rs.length) throw new Error(`filetype: 正则以反斜杠结尾: ${pattern}`);
        i++;
        const n = rs[i];
        const code = n.codePointAt(0) as number;
        atomStart = out.length;
        if (n === 'x') {
          const [h, ni] = hexEscape(i, 2);
          out += `\\x${h}`;
          i = ni;
        } else if (n === 'u') {
          const [h, ni] = hexEscape(i, 4);
          out += `\\u${h}`;
          i = ni;
        } else if (n === 's') {
          out += `[${JAVA_WHITESPACE}]`;
        } else if (n === 'S') {
          out += `[^${JAVA_WHITESPACE}]`;
        } else if (n === 'b') {
          // Java 的 \b 按 Character.isLetterOrDigit 判定单词字符（含 Latin-1 字母），JS 的 \b 只认 ASCII。
          // 只支持出现在整条正则末尾、紧跟在 ASCII 单词字符之后的情形，此时等价于「后面不是单词字符或已到末尾」
          const last = out.length === 0 ? -1 : out.charCodeAt(out.length - 1);
          if (i + 1 !== rs.length || last < 0 || !(isAsciiLetterOrDigit(last) || last === 0x5f)) {
            throw new UnsupportedRegexError();
          }
          out += JAVA_NON_WORD_OR_END;
        } else if (n === 'A') {
          out += '^';
        } else if (n === 'z') {
          out += '$';
        } else if ('dDwWnrtf'.includes(n)) {
          out += `\\${n}`;
        } else if (code < 0x80 && !isAsciiLetterOrDigit(code)) {
          out += literalOutside(n);
        } else {
          // 反向引用 \1、\Z、\p{..}、\Q..\E 等
          throw new UnsupportedRegexError();
        }
        break;
      }
      case '(': {
        if (i + 1 < rs.length && rs[i + 1] === '?') {
          // 只支持 (?:...) 与 (?flags)
          const rest = rs.slice(i + 2).join('');
          if (rest.startsWith(':')) {
            groups.push(out.length);
            out += '(?:';
            i += 2;
          } else {
            const end = rest.indexOf(')');
            const flags = end > 0 ? rest.slice(0, end) : '';
            if (end <= 0 || flags.replace(/[is]/g, '') !== '') throw new UnsupportedRegexError();
            if (flags.includes('s')) dotAll = true;
            if (flags.includes('i')) ignoreCase = true;
            i += 2 + Array.from(flags).length;
          }
        } else {
          groups.push(out.length);
          out += '(';
        }
        break;
      }
      case ')': {
        const start = groups.pop();
        if (start === undefined) throw new Error(`filetype: 正则括号不匹配: ${pattern}`);
        atomStart = start;
        out += ')';
        break;
      }
      case '*':
      case '+':
      case '?':
        out += c;
        if (i + 1 < rs.length) {
          if (rs[i + 1] === '?') {
            out += '?';
            i++;
          } else if (rs[i + 1] === '+') {
            throw new UnsupportedRegexError();
          }
        }
        break;
      case '{': {
        const m = JAVA_REPEAT_PATTERN.exec(rs.slice(i).join(''));
        if (m === null || atomStart < 0) throw new Error(`filetype: 正则量词非法: ${pattern}`);
        out += m[0];
        i += m[0].length - 1;
        if (i + 1 < rs.length) {
          if (rs[i + 1] === '?') {
            out += '?';
            i++;
          } else if (rs[i + 1] === '+') {
            throw new UnsupportedRegexError();
          }
        }
        break;
      }
      case '[':
        atomStart = out.length;
        inClass = true;
        out += '[';
        if (i + 1 < rs.length && rs[i + 1] === '^') {
          out += '^';
          i++;
        }
        break;
      case '.':
        atomStart = out.length;
        out += dotAll ? '[^]' : JAVA_DOT_CLASS;
        break;
      case '|':
      case '^':
      case '$':
        out += c;
        break;
      default:
        atomStart = out.length;
        out += literalOutside(c);
    }
  }
  if (inClass || groups.length !== 0) throw new Error(`filetype: 正则括号不匹配: ${pattern}`);
  return { source: out, flags: ignoreCase ? 'iu' : 'u' };
}

/**
 * 编译 Java 正则。anchoredEnd 为 true 时对应 String.matches（整串匹配），
 * 否则对应 Matcher.lookingAt（从起点开始匹配，不要求匹配到末尾）。
 */
export function compileJavaRegex(pattern: string, anchoredEnd: boolean): RegExp {
  const t = translateJavaRegex(pattern);
  const expr = `^(?:${t.source})${anchoredEnd ? '$' : ''}`;
  return new RegExp(expr, t.flags);
}
