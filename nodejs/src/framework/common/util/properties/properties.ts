/**
 * JDK 17 java.util.Properties 的 load(Reader) 与遍历顺序（移植 Go internal/framework/javaprops，对照数据同源）。
 *
 * Spring Data Redis 把 INFO 的文本按 Properties#load 解析（Converters#toProperties），Jackson 序列化 Properties 与
 * RedisConvert 的 forEach 都按底层 ConcurrentHashMap(8) 的遍历顺序。这里移植 Properties.LineReader、loadConvert 与
 * load0，再按单线程 put 模拟 ConcurrentHashMap 的建表、扩容（transfer 的 lastRun 拆分）、树化（treeifyBin、tryPresize）
 * 与 TreeBin 的插入，得到同样的遍历顺序。JS 字符串本身是 UTF-16 码元序列，与 Java char 一致。
 */

/** 一个键值对。 */
export interface PropertyEntry {
  readonly key: string;
  readonly value: string;
}

/** \uXXXX 不完整或含非十六进制字符（Java IllegalArgumentException("Malformed \\uxxxx encoding.")）。 */
export class MalformedUnicodeError extends Error {
  constructor() {
    super('Malformed \\uxxxx encoding.');
    this.name = 'IllegalArgumentException';
  }
}

/** 按 Properties#load 解析 text，返回按 Properties 遍历顺序排列的键值（同一个键后写的值覆盖、位置不变）。 */
export function loadProperties(text: string): PropertyEntry[] {
  const reader = new LineReader(text);
  const table = new ChmTable(8);
  for (;;) {
    const line = reader.readLine();
    if (line === null) {
      break;
    }
    const [key, value] = splitLine(line);
    table.put(key, value);
  }
  return table.entries();
}

const SPACE = 0x20;
const TAB = 0x09;
const FORM_FEED = 0x0c;
const CR = 0x0d;
const LF = 0x0a;
const BACKSLASH = 0x5c;

function isWhite(c: number): boolean {
  return c === SPACE || c === TAB || c === FORM_FEED;
}

/** Properties.LineReader：读出一个逻辑行（跳过注释与空行、合并续行、去掉行首空白），按 UTF-16 码元处理。 */
class LineReader {
  private off = 0;

  constructor(private readonly input: string) {}

  /** null 对应 Java 返回 -1。 */
  readLine(): number[] | null {
    const input = this.input;
    let buf: number[] = [];
    let skipWhiteSpace = true;
    let appendedLineBegin = false;
    let precedingBackslash = false;
    for (;;) {
      if (this.off >= input.length) {
        if (buf.length === 0) {
          return null;
        }
        if (precedingBackslash) {
          buf = buf.slice(0, -1);
        }
        return buf;
      }
      let c = input.charCodeAt(this.off++);
      if (skipWhiteSpace) {
        if (isWhite(c)) {
          continue;
        }
        if (!appendedLineBegin && (c === CR || c === LF)) {
          continue;
        }
        skipWhiteSpace = false;
        appendedLineBegin = false;
      }
      if (buf.length === 0 && (c === 0x23 || c === 0x21)) {
        // 注释（# 或 !）读到行尾；文件在注释里结束时返回 -1
        for (;;) {
          if (this.off >= input.length) {
            return null;
          }
          c = input.charCodeAt(this.off++);
          if (c === CR || c === LF) {
            break;
          }
        }
        skipWhiteSpace = true;
        continue;
      }
      if (c !== LF && c !== CR) {
        buf.push(c);
        precedingBackslash = c === BACKSLASH && !precedingBackslash;
        continue;
      }
      if (buf.length === 0) {
        skipWhiteSpace = true;
        continue;
      }
      if (this.off >= input.length) {
        if (precedingBackslash) {
          buf = buf.slice(0, -1);
        }
        return buf;
      }
      if (!precedingBackslash) {
        return buf;
      }
      // 续行：去掉行尾的反斜杠，跳过下一行的行首空白；\r\n 当作一个换行
      buf = buf.slice(0, -1);
      skipWhiteSpace = true;
      appendedLineBegin = true;
      precedingBackslash = false;
      if (c === CR && input.charCodeAt(this.off) === LF) {
        this.off++;
      }
    }
  }
}

/** Properties#load0：键在第一个未转义的 `=`、`:` 或空白处结束；值跳过分隔符两侧的空白（最多再吃一个 `=` 或 `:`）。 */
function splitLine(line: readonly number[]): [string, string] {
  const limit = line.length;
  let keyLen = 0;
  let valueStart = limit;
  let hasSep = false;
  let precedingBackslash = false;
  while (keyLen < limit) {
    const c = line[keyLen] ?? 0;
    if ((c === 0x3d || c === 0x3a) && !precedingBackslash) {
      valueStart = keyLen + 1;
      hasSep = true;
      break;
    } else if (isWhite(c) && !precedingBackslash) {
      valueStart = keyLen + 1;
      break;
    }
    precedingBackslash = c === BACKSLASH && !precedingBackslash;
    keyLen++;
  }
  while (valueStart < limit) {
    const c = line[valueStart] ?? 0;
    if (!isWhite(c)) {
      if (!hasSep && (c === 0x3d || c === 0x3a)) {
        hasSep = true;
      } else {
        break;
      }
    }
    valueStart++;
  }
  return [loadConvert(line, 0, keyLen), loadConvert(line, valueStart, limit - valueStart)];
}

function hexDigit(c: number): number {
  if (c >= 0x30 && c <= 0x39) {
    return c - 0x30;
  }
  if (c >= 0x61 && c <= 0x66) {
    return c - 0x61 + 10;
  }
  if (c >= 0x41 && c <= 0x46) {
    return c - 0x41 + 10;
  }
  throw new MalformedUnicodeError();
}

/** Properties#loadConvert：处理 \uXXXX、\t、\r、\n、\f，其它 `\x` 得到 x。 */
function loadConvert(input: readonly number[], start: number, length: number): string {
  const end = start + length;
  const out: number[] = [];
  let off = start;
  while (off < end) {
    let c = input[off++] ?? 0;
    if (c !== BACKSLASH) {
      out.push(c);
      continue;
    }
    // 反斜杠不会是区间的最后一个字符（readLine 去掉了行尾的单个反斜杠，键在未转义的分隔符处结束）
    c = input[off++] ?? 0;
    if (c === 0x75) {
      if (off > end - 4) {
        throw new MalformedUnicodeError();
      }
      let value = 0;
      for (let i = 0; i < 4; i++) {
        value = (value << 4) + hexDigit(input[off++] ?? 0);
      }
      out.push(value & 0xffff);
      continue;
    }
    switch (c) {
      case 0x74:
        c = TAB;
        break;
      case 0x72:
        c = CR;
        break;
      case 0x6e:
        c = LF;
        break;
      case 0x66:
        c = FORM_FEED;
        break;
      default:
        break;
    }
    out.push(c);
  }
  return fromCodeUnits(out);
}

function fromCodeUnits(units: readonly number[]): string {
  let result = '';
  for (let i = 0; i < units.length; i += 4096) {
    result += String.fromCharCode(...units.slice(i, i + 4096));
  }
  return result;
}

// ConcurrentHashMap 的常量（JDK 17）
const LOAD_FACTOR = Math.fround(0.75);
const TREEIFY_THRESHOLD = 8;
const UNTREEIFY_THRESHOLD = 6;
const MIN_TREEIFY_CAPACITY = 64;
const MAXIMUM_CAPACITY = 1 << 30;
const HASH_BITS = 0x7fffffff;
const DEFAULT_CAPACITY = 16;

interface ChmNode {
  readonly hash: number;
  readonly key: string;
  value: string;
}

/** 一个桶：链表或 TreeBin，nodes 是遍历顺序（链表的 next、TreeBin 的 first 链）。 */
interface Bin {
  tree: boolean;
  nodes: ChmNode[];
}

/** String#hashCode（32 位有符号）。 */
export function javaStringHashCode(text: string): number {
  let h = 0;
  for (let i = 0; i < text.length; i++) {
    h = (Math.imul(31, h) + text.charCodeAt(i)) | 0;
  }
  return h;
}

/** Long#hashCode：(int) (value ^ (value >>> 32))，键为十进制文本。 */
export function javaLongHashCode(text: string): number {
  const value = BigInt.asUintN(64, BigInt(text));
  return Number(BigInt.asIntN(32, value ^ (value >> 32n)));
}

/** ConcurrentHashMap#spread。 */
function spread(h: number): number {
  return (h ^ (h >>> 16)) & HASH_BITS;
}

function tableSizeFor(c: number): number {
  let n = 1;
  while (n < c) {
    n *= 2;
  }
  return Math.min(n, MAXIMUM_CAPACITY);
}

function newBin(nodes: ChmNode[], tree: boolean): Bin | null {
  return nodes.length === 0 ? null : { tree, nodes };
}

/** 单线程使用的 ConcurrentHashMap：只模拟 put 与遍历顺序。导出供单测检查表形。 */
export class ChmTable {
  bins: Array<Bin | null> | null = null;
  count = 0;
  sizeCtl: number;

  /**
   * ConcurrentHashMap(initialCapacity)：sizeCtl = tableSizeFor((long)(1.0 + initialCapacity / 0.75f))；initialCapacity 为
   * null 时同无参构造（sizeCtl 为 0，建表时取 16）。hashCode 是键的 Java hashCode（默认 String#hashCode，键为文本形式）。
   */
  constructor(
    initialCapacity: number | null,
    private readonly hashCode: (key: string) => number = javaStringHashCode,
  ) {
    if (initialCapacity === null) {
      this.sizeCtl = 0;
      return;
    }
    const size = Math.trunc(1.0 + Math.fround(Math.fround(initialCapacity) / LOAD_FACTOR));
    this.sizeCtl = size >= MAXIMUM_CAPACITY ? MAXIMUM_CAPACITY : tableSizeFor(size);
  }

  /** ConcurrentHashMap#putVal（onlyIfAbsent=false）。 */
  put(key: string, value: string): void {
    const h = spread(this.hashCode(key));
    const bins = this.bins ?? this.initTable();
    const i = (bins.length - 1) & h;
    const b = bins[i] ?? null;
    let binCount = 0;
    if (b === null) {
      bins[i] = { tree: false, nodes: [{ hash: h, key, value }] };
    } else if (!b.tree) {
      // binCount 是遍历到的节点个数：命中第 j 个为 j+1，追加到长度 L 的链表末尾为 L
      binCount = b.nodes.length;
      let replaced = false;
      for (let j = 0; j < b.nodes.length; j++) {
        const n = b.nodes[j];
        if (n !== undefined && n.hash === h && n.key === key) {
          n.value = value;
          binCount = j + 1;
          replaced = true;
          break;
        }
      }
      if (!replaced) {
        b.nodes.push({ hash: h, key, value });
      }
      if (binCount >= TREEIFY_THRESHOLD) {
        this.treeifyBin(i);
      }
      if (replaced) {
        return;
      }
    } else {
      // TreeBin#putTreeVal：已有的键原地替换；新节点放在 first 链的最前面
      binCount = 2;
      const found = b.nodes.find((n) => n.hash === h && n.key === key);
      if (found !== undefined) {
        found.value = value;
        return;
      }
      b.nodes.unshift({ hash: h, key, value });
    }
    this.addCount(binCount);
  }

  private initTable(): Array<Bin | null> {
    const n = this.sizeCtl > 0 ? this.sizeCtl : DEFAULT_CAPACITY;
    this.bins = new Array<Bin | null>(n).fill(null);
    this.sizeCtl = n - (n >>> 2);
    return this.bins;
  }

  /** 计数加一后，元素数达到 sizeCtl 时扩容，直到低于阈值。 */
  private addCount(check: number): void {
    this.count++;
    if (check < 0) {
      return;
    }
    while (this.count >= this.sizeCtl && (this.bins?.length ?? 0) < MAXIMUM_CAPACITY) {
      this.transfer();
    }
  }

  /** 表长不足 64 时改为 tryPresize(n << 1)，否则把链表换成 TreeBin（顺序不变）。 */
  private treeifyBin(index: number): void {
    const n = this.bins?.length ?? 0;
    if (n < MIN_TREEIFY_CAPACITY) {
      this.tryPresize(n << 1);
      return;
    }
    const b = this.bins?.[index] ?? null;
    if (b !== null && !b.tree) {
      b.tree = true;
    }
  }

  private tryPresize(size: number): void {
    const c = size >= MAXIMUM_CAPACITY >>> 1 ? MAXIMUM_CAPACITY : tableSizeFor(size + (size >>> 1) + 1);
    while (c > this.sizeCtl && (this.bins?.length ?? 0) < MAXIMUM_CAPACITY) {
      this.transfer();
    }
  }

  /**
   * 扩容到两倍：链表按 lastRun 拆分（lastRun 起的尾段保持原序，之前的节点逐个头插，顺序反转）；TreeBin 按原序拆成
   * 高低两段，不超过 6 个节点时退回链表。
   */
  private transfer(): void {
    const bins = this.bins ?? [];
    const n = bins.length;
    const next = new Array<Bin | null>(n * 2).fill(null);
    bins.forEach((b, i) => {
      if (b === null) {
        return;
      }
      if (b.tree) {
        const lo = b.nodes.filter((x) => (x.hash & n) === 0);
        const hi = b.nodes.filter((x) => (x.hash & n) !== 0);
        next[i] = newBin(lo, lo.length > UNTREEIFY_THRESHOLD);
        next[i + n] = newBin(hi, hi.length > UNTREEIFY_THRESHOLD);
        return;
      }
      let runBit = (b.nodes[0]?.hash ?? 0) & n;
      let lastRun = 0;
      for (let j = 1; j < b.nodes.length; j++) {
        const bit = (b.nodes[j]?.hash ?? 0) & n;
        if (bit !== runBit) {
          runBit = bit;
          lastRun = j;
        }
      }
      let lo: ChmNode[] = [];
      let hi: ChmNode[] = [];
      if (runBit === 0) {
        lo = b.nodes.slice(lastRun);
      } else {
        hi = b.nodes.slice(lastRun);
      }
      for (let j = 0; j < lastRun; j++) {
        const x = b.nodes[j];
        if (x === undefined) {
          continue;
        }
        if ((x.hash & n) === 0) {
          lo = [x, ...lo];
        } else {
          hi = [x, ...hi];
        }
      }
      next[i] = newBin(lo, false);
      next[i + n] = newBin(hi, false);
    });
    this.bins = next;
    this.sizeCtl = n * 2 - (n >>> 1);
  }

  /** 按 Traverser 的顺序：桶下标从小到大，桶内按 next 链。 */
  entries(): PropertyEntry[] {
    const result: PropertyEntry[] = [];
    for (const b of this.bins ?? []) {
      for (const n of b?.nodes ?? []) {
        result.push({ key: n.key, value: n.value });
      }
    }
    return result;
  }
}
