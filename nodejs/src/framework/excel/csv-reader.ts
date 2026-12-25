/** CSV 解析，规则同 commons-csv 1.14.1 `CSVFormat.DEFAULT`（Fesod 读取 CSV 的默认格式）。 */
import { SystemError } from '../common/exception/service-exception.js';
import { isJavaWhitespace } from '../common/util/string/string.js';
import { javaUtf8 } from '../web/binding/content-disposition.js';

const UTF8_BOM = Buffer.from([0xef, 0xbb, 0xbf]);

/**
 * 按 UTF-8 解码（去掉开头的一个 BOM，非法字节替换为 U+FFFD）后逐条产出记录：
 * - 逗号分隔，CR、LF、CRLF 都是换行，空行不算记录；
 * - 字段以双引号开头时到配对的双引号结束，`""` 表示一个双引号，其间可以有逗号和换行；其它位置的双引号是普通字符；
 * - 结束的双引号之后到分隔符之间只能是空白，否则报错；
 * - 双引号到结尾都没有配对时，丢弃这条记录并正常结束（Fesod `isBenignCsvParseException`）。
 */
export function* readCsvRecords(content: Buffer): Generator<string[], void, undefined> {
  const text = javaUtf8(content.subarray(0, 3).equals(UTF8_BOM) ? content.subarray(3) : content);
  let pos = 0;
  let count = 0;
  let record: string[] = [];
  for (;;) {
    if (record.length === 0) {
      while (text[pos] === '\r' || text[pos] === '\n') {
        pos++;
      }
      if (pos >= text.length) {
        return;
      }
    }
    let value = '';
    const quoted = text[pos] === '"';
    if (quoted) {
      pos++;
      for (;;) {
        const quote = text.indexOf('"', pos);
        if (quote < 0) {
          return;
        }
        value += text.slice(pos, quote);
        pos = quote + 1;
        if (text[pos] !== '"') {
          break;
        }
        value += '"';
        pos++;
      }
    }
    const start = pos;
    while (pos < text.length && text[pos] !== ',' && text[pos] !== '\r' && text[pos] !== '\n') {
      if (quoted && !isJavaWhitespace(text.charCodeAt(pos))) {
        throw new SystemError(`CSV 文件无法解析：第 ${count + 1} 条记录的双引号之后有多余字符`);
      }
      pos++;
    }
    record.push(quoted ? value : text.slice(start, pos));
    if (text[pos] === ',') {
      pos++;
      continue;
    }
    count++;
    yield record;
    record = [];
  }
}
