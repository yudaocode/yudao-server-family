/**
 * 邮件头的编码与折行（同 Go system/mail/header.go）。
 *
 * 目标是与固定 Java 基线（Hutool 6.0.0-M22 + Angus Mail 2.0.5）发出的邮件头有相同的折行位置：Go 侧用本机实跑的 SMTP
 * 对话（output/go/mail-smtp-probe）逐字节对照了 To、Cc、From 与 ASCII 主题。这里按观察到的规则独立实现（宽度 76、在连续
 * 空白的起点折行、地址整个换行并以制表符续行），没有移植 Jakarta Mail 源码（EPL-2.0）。编码字一律用 UTF-8 的 B 编码
 * （Java 在 ASCII 占多数时选 Q 编码，编码字的切分也不同），解码结果相同。
 *
 * 宽度按 UTF-8 字节计（同 Go）：内部把文本转成每个字符代表一个字节的「字节串」（latin1）处理，折行只在 ASCII 空白处
 * 断开，不会拆开多字节字符，最后再转回字符串。
 */

/** 折行的目标宽度（Java 实跑同为 76）。 */
export const HEADER_LINE_LIMIT = 76;

const WORD_PREFIX = '=?UTF-8?B?';
const WORD_SUFFIX = '?=';

function toBytes(text: string): string {
  return Buffer.from(text, 'utf8').toString('latin1');
}

function fromBytes(bytes: string): string {
  return Buffer.from(bytes, 'latin1').toString('utf8');
}

/** 含控制字符（制表符除外）或非 ASCII 字节时要编码；CR、LF 也编码，避免邮件头注入。 */
function needsEncoding(bytes: string): boolean {
  for (let i = 0; i < bytes.length; i++) {
    const c = bytes.charCodeAt(i);
    if ((c < 0x20 && c !== 0x09) || c >= 0x7f) {
      return true;
    }
  }
  return false;
}

function isRuneStart(byte: number): boolean {
  return (byte & 0xc0) !== 0x80;
}

/**
 * 把文本编码成一组不超过 75 个字符的 UTF-8 B 编码字，用空格连接；首个编码字按 used 留出本行已用的宽度。多字节字符不拆开。
 */
function encodeWords(used: number, bytes: string): string {
  const overhead = WORD_PREFIX.length + WORD_SUFFIX.length;
  let avail = HEADER_LINE_LIMIT - used;
  const words: string[] = [];
  let rest = bytes;
  while (rest !== '') {
    // 编码后的长度是 overhead + 4*ceil(n/3)，取能放下的最大字节数，再退到字符边界（整数除法向零取整，同 Go）
    const maxBytes = Math.max(Math.trunc((avail - overhead) / 4) * 3, 1);
    let n = Math.min(maxBytes, rest.length);
    while (n < rest.length && n > 0 && !isRuneStart(rest.charCodeAt(n))) {
      n--;
    }
    if (n === 0) {
      // 单个字符超过可用宽度：整个字符单独成字
      n = 1;
      while (n < rest.length && !isRuneStart(rest.charCodeAt(n))) {
        n++;
      }
    }
    words.push(WORD_PREFIX + Buffer.from(rest.slice(0, n), 'latin1').toString('base64') + WORD_SUFFIX);
    rest = rest.slice(n);
    avail = HEADER_LINE_LIMIT - 1; // 之后的编码字折到以空格开头的新行
  }
  return words.join(' ');
}

function isSpace(c: string | undefined): boolean {
  return c === ' ' || c === '\t';
}

/**
 * 折行位置是一段连续空白（空格、制表符）的第一个字符：取位置不超过 width 的最后一个，都超过时取第一个，没有空白时为 -1。
 * afterSpace 表示 text 之前紧挨着空白（那时开头的空白不算新的一段）。
 */
function foldPoint(text: string, width: number, afterSpace: boolean): number {
  let cut = -1;
  let previousSpace = afterSpace;
  for (let i = 0; i < text.length; i++) {
    const space = isSpace(text[i]);
    if (space && !previousSpace) {
      if (i > width && cut >= 0) {
        break;
      }
      cut = i;
      if (i > width) {
        break;
      }
    }
    previousSpace = space;
  }
  return cut;
}

/**
 * 去掉末尾的空白；本行放不下（已用 used 个字符，宽度 76）时在空白处折行：CRLF 之后保留原来的那个空白字符，新行已用 1 个
 * 字符。没有可折的空白时余下部分整段保留。
 */
function foldText(used: number, bytes: string): string {
  let text = bytes.replace(/[ \t\r\n]+$/, '');
  let width = used;
  let out = '';
  let afterSpace = false;
  while (width + text.length > HEADER_LINE_LIMIT) {
    const cut = foldPoint(text, HEADER_LINE_LIMIT - width, afterSpace);
    if (cut < 0) {
      break;
    }
    out += `${text.slice(0, cut)}\r\n${text[cut]}`;
    text = text.slice(cut + 1);
    width = 1;
    afterSpace = true;
  }
  return out + text;
}

/** 主题：需要时编码，再按 `Subject: ` 之后的宽度折行。 */
export function subjectHeader(subject: string): string {
  const used = 'Subject: '.length;
  const bytes = toBytes(subject);
  return fromBytes(foldText(used, needsEncoding(bytes) ? encodeWords(used, bytes) : bytes));
}

/**
 * 一个地址：没有名称时只有地址（与 Java 相同，不加尖括号）；名称需要编码时用编码字，含 RFC 5322 特殊字符的 ASCII 名称
 * 加引号。
 */
export function addressText(name: string, address: string): string {
  if (name === '') {
    return address;
  }
  const bytes = toBytes(name);
  let phrase: string;
  if (needsEncoding(bytes)) {
    phrase = encodeWords(0, bytes);
  } else if (/[()<>@,;:\\".[\]]/.test(name)) {
    phrase = `"${name.replace(/[\\"]/g, (c) => `\\${c}`)}"`;
  } else {
    phrase = name;
  }
  return `${phrase} <${address}>`;
}

/**
 * 地址列表：用 `, ` 连接；某个地址（自身先折行）的第一行放不下时，去掉前面逗号后的空格，整个地址换到以制表符开头的新行
 * （制表符按 8 个字符计宽）。
 */
export function addressList(used: number, addresses: readonly string[]): string {
  let width = used;
  let out = '';
  addresses.forEach((address, index) => {
    if (index > 0) {
      out += ', ';
      width += 2;
    }
    const text = foldText(0, toBytes(address));
    const firstBreak = text.indexOf('\r\n');
    const firstLine = firstBreak < 0 ? text : text.slice(0, firstBreak);
    if (width + firstLine.length > HEADER_LINE_LIMIT) {
      if (out.endsWith(' ')) {
        out = out.slice(0, -1);
      }
      out += '\r\n\t';
      width = 8;
    }
    out += text;
    width = firstBreak >= 0 ? text.length - text.lastIndexOf('\r\n') - 2 : width + text.length;
  });
  return fromBytes(out);
}
