/**
 * 解析 XLSX 之前的 zip 检查（与 Rust `framework::excel` 已验收的规则相同）：按中央目录逐条目用 zlib 实际解压计数（声明的
 * 大小可以伪造），总解压量不超过 256 MB；单条目解压超过 100 KB 后压缩比不超过 100 倍（POI `ZipSecureFile` 的
 * MIN_INFLATE_RATIO 0.01）；条目数不超过 1000（POI `ZipSecureFile` 的 MAX_FILE_COUNT）。
 * ExcelJS（jszip）自身没有解压上限，这一层由这里提供。256 MB 总量是 POI 没有的额外上限（与 Rust 一致）。
 */
import zlib from 'node:zlib';

export const MAX_ENTRIES = 1000;
export const MAX_TOTAL_BYTES = 256 * 1024 * 1024;
/** 条目解压超过这个字节数后才检查压缩比。 */
export const RATIO_CHECK_FROM = 100 * 1024;
export const MAX_RATIO = 100;

export class ZipGuardError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ZipGuardError';
  }
}

export interface ZipEntryInfo {
  readonly name: string;
  readonly compressed: number;
  readonly actual: number;
}

function findEndOfCentralDirectory(buf: Buffer): number {
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 22 - 0xffff); i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      return i;
    }
  }
  throw new ZipGuardError('不是 zip：找不到中央目录结尾');
}

/** 返回各条目的压缩与实际大小；违反限额或结构损坏时抛 ZipGuardError。 */
export async function checkZip(buf: Buffer): Promise<ZipEntryInfo[]> {
  const eocd = findEndOfCentralDirectory(buf);
  const count = buf.readUInt16LE(eocd + 10);
  let offset = buf.readUInt32LE(eocd + 16);
  if (count === 0xffff || offset === 0xffffffff) {
    throw new ZipGuardError('不支持 zip64');
  }
  if (count > MAX_ENTRIES) {
    throw new ZipGuardError(`条目数 ${count} 超过 ${MAX_ENTRIES}`);
  }
  let total = 0;
  const entries: ZipEntryInfo[] = [];
  for (let i = 0; i < count; i++) {
    if (offset + 46 > buf.length || buf.readUInt32LE(offset) !== 0x02014b50) {
      throw new ZipGuardError('中央目录损坏');
    }
    const method = buf.readUInt16LE(offset + 10);
    const compressed = buf.readUInt32LE(offset + 20);
    const nameLength = buf.readUInt16LE(offset + 28);
    const extraLength = buf.readUInt16LE(offset + 30);
    const commentLength = buf.readUInt16LE(offset + 32);
    const local = buf.readUInt32LE(offset + 42);
    const name = buf.subarray(offset + 46, offset + 46 + nameLength).toString('utf8');
    offset += 46 + nameLength + extraLength + commentLength;
    if (local + 30 > buf.length || buf.readUInt32LE(local) !== 0x04034b50) {
      throw new ZipGuardError(`条目 ${name} 的本地头损坏`);
    }
    const dataStart = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
    if (dataStart + compressed > buf.length) {
      throw new ZipGuardError(`条目 ${name} 被截断`);
    }
    const data = buf.subarray(dataStart, dataStart + compressed);
    let actual: number;
    if (method === 0) {
      actual = compressed;
      checkLimits(name, compressed, actual, total + actual);
    } else if (method === 8) {
      actual = await inflateCount(name, data, compressed, total);
    } else {
      throw new ZipGuardError(`条目 ${name} 的压缩方法 ${method} 不支持`);
    }
    total += actual;
    entries.push({ name, compressed, actual });
  }
  return entries;
}

function checkLimits(name: string, compressed: number, actual: number, total: number): void {
  if (actual > RATIO_CHECK_FROM && actual > compressed * MAX_RATIO) {
    throw new ZipGuardError(`条目 ${name} 压缩比超过 ${MAX_RATIO} 倍（${compressed} → 至少 ${actual}）`);
  }
  if (total > MAX_TOTAL_BYTES) {
    throw new ZipGuardError(`解压总量超过 ${MAX_TOTAL_BYTES} 字节`);
  }
}

/** 流式解压只计数、不保留输出；任一限额越界立即中止（与 POI ZipSecureFile 边读边检查相同），内存只占 zlib 的块缓冲。 */
function inflateCount(name: string, data: Buffer, compressed: number, totalBefore: number): Promise<number> {
  return new Promise((resolve, reject) => {
    const inflate = zlib.createInflateRaw();
    let actual = 0;
    let settled = false;
    const fail = (error: unknown): void => {
      if (!settled) {
        settled = true;
        inflate.destroy();
        reject(error instanceof ZipGuardError ? error : new ZipGuardError(`条目 ${name} 解压失败：${(error as Error).message}`));
      }
    };
    inflate.on('data', (chunk: Buffer) => {
      actual += chunk.length;
      try {
        checkLimits(name, compressed, actual, totalBefore + actual);
      } catch (error) {
        fail(error);
      }
    });
    inflate.on('error', fail);
    inflate.on('end', () => {
      if (!settled) {
        settled = true;
        resolve(actual);
      }
    });
    inflate.end(data);
  });
}
