/**
 * 代码生成用到的 hutool 5.8.48 字符串工具（CharSequenceUtil、NamingCase）与 MyBatis Plus NamingStrategy。按码点处理
 * （Java 按 UTF-16 码元，只在增补平面字符上有差别，同 Go）。
 */

const UPPER = /^\p{Lu}$/u;
const LOWER = /^\p{Ll}$/u;

/** Java Character#toUpperCase 的单字符映射：映射成多个字符时保持原样。 */
function upperChar(char: string): string {
  const upper = char.toUpperCase();
  return Array.from(upper).length === 1 ? upper : char;
}

/** Java Character#toLowerCase 的单字符映射。 */
function lowerChar(char: string): string {
  const lower = char.toLowerCase();
  return Array.from(lower).length === 1 ? lower : char;
}

function isUpper(char: string | undefined): boolean {
  return char !== undefined && UPPER.test(char);
}

function isLower(char: string | undefined): boolean {
  return char !== undefined && LOWER.test(char);
}

/** hutool upperFirst：首字符转大写。 */
export function upperFirst(text: string): string {
  const first = text.codePointAt(0);
  if (first === undefined) {
    return '';
  }
  const char = String.fromCodePoint(first);
  return upperChar(char) + text.slice(char.length);
}

/** hutool lowerFirst：首字符转小写。 */
export function lowerFirst(text: string): string {
  const first = text.codePointAt(0);
  if (first === undefined) {
    return '';
  }
  const char = String.fromCodePoint(first);
  return lowerChar(char) + text.slice(char.length);
}

/** hutool removePrefix：区分大小写地去掉前缀。 */
export function removePrefix(text: string, prefix: string): string {
  return prefix !== '' && text.startsWith(prefix) ? text.slice(prefix.length) : text;
}

/** hutool equalsIgnoreCase。 */
export function equalsIgnoreCase(a: string, b: string): boolean {
  return a.toLowerCase() === b.toLowerCase();
}

/** hutool endWithIgnoreCase。 */
export function endsWithIgnoreCase(text: string, suffix: string): boolean {
  return text.toLowerCase().endsWith(suffix.toLowerCase());
}

/** hutool removeSuffixIgnoreCase。 */
export function removeSuffixIgnoreCase(text: string, suffix: string): string {
  if (suffix !== '' && endsWithIgnoreCase(text, suffix)) {
    const chars = Array.from(text);
    return chars.slice(0, chars.length - Array.from(suffix).length).join('');
  }
  return text;
}

/** hutool subBefore(text, sep, false)：第一个分隔符之前；没有分隔符时为原串。 */
export function subBefore(text: string, separator: string): string {
  const index = text.indexOf(separator);
  return index < 0 ? text : text.slice(0, index);
}

/** hutool subAfter(text, sep, false)：第一个分隔符之后；没有分隔符时为空串。 */
export function subAfter(text: string, separator: string): string {
  const index = text.indexOf(separator);
  return index < 0 ? '' : text.slice(index + separator.length);
}

/** hutool toCamelCase(text, '_')：不含 `_` 时原样返回；否则 `_` 之后的字符大写，其余小写，丢弃 `_`。 */
export function toCamelCase(text: string): string {
  if (!text.includes('_')) {
    return text;
  }
  let out = '';
  let upper = false;
  for (const char of text) {
    if (char === '_') {
      upper = true;
    } else if (upper) {
      out += upperChar(char);
      upper = false;
    } else {
      out += lowerChar(char);
    }
  }
  return out;
}

/** hutool NamingCase#toSymbolCase：驼峰转分隔符形式，连续大写按专有名词保留（`ABCDef` → `ABC_def`）。 */
export function toSymbolCase(text: string, symbol: string): string {
  const chars = Array.from(text);
  let out = '';
  chars.forEach((original, i) => {
    let char = original;
    if (isUpper(char)) {
      const next = chars[i + 1];
      const nextLowerOrNone = next === undefined || isLower(next);
      if (i === 0) {
        if (nextLowerOrNone) {
          char = lowerChar(char);
        }
      } else if (chars[i - 1] === symbol) {
        if (nextLowerOrNone) {
          char = lowerChar(char);
        }
      } else if (isLower(chars[i - 1])) {
        out += symbol;
        if (nextLowerOrNone || (next !== undefined && next >= '0' && next <= '9')) {
          char = lowerChar(char);
        }
      } else if (isLower(next)) {
        out += symbol;
        char = lowerChar(char);
      }
    }
    out += char;
  });
  return out;
}

/** hutool toUnderlineCase。 */
export function toUnderlineCase(text: string): string {
  return toSymbolCase(text, '_');
}

/** CodegenBuilder#sanitizeComment：英文双引号、单引号换成中文引号。 */
export function sanitizeComment(comment: string): string {
  return comment.replaceAll('"', '“').replaceAll("'", '‘');
}

/** hutool StrUtil.count：不重叠的出现次数。 */
export function countOf(text: string, needle: string): number {
  return needle === '' ? 0 : text.split(needle).length - 1;
}

/** yudao StrUtils.removeLineContains：按 `\n` 切分（Java split 丢弃末尾空串），去掉包含指定内容的行。 */
export function removeLineContains(content: string, sequence: string): string {
  if (content === '' || sequence === '') {
    return content;
  }
  const lines = content.split('\n');
  while (lines.length > 0 && lines[lines.length - 1] === '') {
    lines.pop();
  }
  return lines.filter((line) => !line.includes(sequence)).join('\n');
}

/**
 * MyBatis Plus NamingStrategy#underlineToCamel：全大写（含数字、`_`、`/`）或同时含大写与 `_`/`/` 时先整体转小写，
 * 再按 `_` 切分、去掉空段，第一段首字母小写、其余段首字母大写。
 */
export function underlineToCamel(name: string): string {
  if (name.trim() === '') {
    return '';
  }
  let capitalMode = true;
  let hasUpper = false;
  let hasSeparator = false;
  for (const char of name) {
    const upper = char >= 'A' && char <= 'Z';
    const separator = char === '_' || char === '/';
    hasUpper ||= upper;
    hasSeparator ||= separator;
    if (!(upper || separator || (char >= '0' && char <= '9'))) {
      capitalMode = false;
    }
  }
  const source = capitalMode || (hasUpper && hasSeparator) ? name.toLowerCase() : name;
  let out = '';
  for (const part of source.split('_')) {
    if (part.trim() === '') {
      continue;
    }
    out += out === '' ? lowerFirst(part) : upperFirst(part);
  }
  return out;
}
