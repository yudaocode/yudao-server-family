/**
 * 只够读 tika-mimetypes.xml 的小型 XML 解析器（对应 Go 的 encoding/xml 严格模式，不引入依赖）：
 * 元素、属性、预定义实体与字符引用、注释、处理指令、CDATA；DOCTYPE 整段跳过。遇到格式错误抛出 Error。
 * 不做命名空间处理，元素与属性都按原始 qName 交给回调。
 */
export interface XmlHandler {
  startElement(name: string, attrs: ReadonlyMap<string, string>): void;
  endElement(name: string): void;
}

const PREDEFINED_ENTITIES: Readonly<Record<string, string>> = {
  lt: '<',
  gt: '>',
  amp: '&',
  quot: '"',
  apos: "'",
};

function isSpace(c: string): boolean {
  return c === ' ' || c === '\t' || c === '\n' || c === '\r';
}

function decodeEntities(raw: string): string {
  if (!raw.includes('&')) return raw;
  return raw.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|[A-Za-z_][\w.-]*);/g, (_all, body: string) => {
    if (body.startsWith('#')) {
      const code = body[1] === 'x' ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10);
      if (!(code > 0 && code <= 0x10ffff) || (code >= 0xd800 && code < 0xe000)) {
        throw new Error(`xml: 非法字符引用 &${body};`);
      }
      return String.fromCodePoint(code);
    }
    const v = PREDEFINED_ENTITIES[body];
    if (v === undefined) throw new Error(`xml: 未声明的实体 &${body};`);
    return v;
  });
}

export function parseXml(text: string, handler: XmlHandler): void {
  const stack: string[] = [];
  let pos = 0;
  const n = text.length;
  const fail = (msg: string): never => {
    throw new Error(`xml: ${msg}（位置 ${pos}）`);
  };
  const skipSpace = (): void => {
    while (pos < n && isSpace(text[pos])) pos++;
  };
  const skipTo = (terminator: string, what: string): void => {
    const end = text.indexOf(terminator, pos);
    if (end === -1) fail(`${what}未结束`);
    pos = end + terminator.length;
  };
  const readName = (): string => {
    const start = pos;
    while (pos < n && !isSpace(text[pos]) && !'=/>'.includes(text[pos])) pos++;
    if (pos === start) fail('缺少名称');
    return text.slice(start, pos);
  };

  while (pos < n) {
    const lt = text.indexOf('<', pos);
    if (lt === -1) {
      if (text.slice(pos).trim() !== '' || stack.length > 0) fail('文档末尾有多余内容');
      break;
    }
    pos = lt;
    if (text.startsWith('<?', pos)) {
      skipTo('?>', '处理指令');
    } else if (text.startsWith('<!--', pos)) {
      pos += 4;
      skipTo('-->', '注释');
    } else if (text.startsWith('<![CDATA[', pos)) {
      pos += 9;
      skipTo(']]>', 'CDATA');
    } else if (text.startsWith('<!', pos)) {
      // DOCTYPE：跳到不在方括号内的 `>`
      let depth = 0;
      pos += 2;
      while (pos < n && !(text[pos] === '>' && depth === 0)) {
        if (text[pos] === '[') depth++;
        else if (text[pos] === ']') depth--;
        pos++;
      }
      if (pos >= n) fail('DOCTYPE 未结束');
      pos++;
    } else if (text.startsWith('</', pos)) {
      pos += 2;
      const name = readName();
      skipSpace();
      if (text[pos] !== '>') fail('结束标签缺少 >');
      pos++;
      if (stack.pop() !== name) fail(`结束标签 ${name} 与开始标签不匹配`);
      handler.endElement(name);
    } else {
      pos++;
      const name = readName();
      const attrs = new Map<string, string>();
      let selfClosing = false;
      for (;;) {
        skipSpace();
        if (pos >= n) fail('开始标签未结束');
        if (text[pos] === '>') {
          pos++;
          break;
        }
        if (text.startsWith('/>', pos)) {
          pos += 2;
          selfClosing = true;
          break;
        }
        const attr = readName();
        skipSpace();
        if (text[pos] !== '=') fail(`属性 ${attr} 缺少 =`);
        pos++;
        skipSpace();
        const quote = text[pos];
        if (quote !== '"' && quote !== "'") fail(`属性 ${attr} 的值缺少引号`);
        const end = text.indexOf(quote, pos + 1);
        if (end === -1) fail(`属性 ${attr} 的值未结束`);
        const raw = text.slice(pos + 1, end);
        if (raw.includes('<')) fail(`属性 ${attr} 的值含有 <`);
        if (attrs.has(attr)) fail(`属性 ${attr} 重复`);
        attrs.set(attr, decodeEntities(raw));
        pos = end + 1;
      }
      handler.startElement(name, attrs);
      if (selfClosing) handler.endElement(name);
      else stack.push(name);
    }
  }
  if (stack.length > 0) fail(`元素 ${stack[stack.length - 1]} 未关闭`);
}
