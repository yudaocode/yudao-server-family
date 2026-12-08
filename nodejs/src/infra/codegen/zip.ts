/**
 * hutool ZipUtil.zip(OutputStream, String[] paths, InputStream[] ins) 的输出：按顺序写入各文件，DEFLATED，不写目录项，
 * 文件名按 UTF-8（通用标志位第 11 位）。修改时间是服务端时区的本地时间（DOS 时间，精度 2 秒）。
 */
import { crc32, deflateRawSync } from 'node:zlib';

export interface ZipEntry {
  readonly path: string;
  readonly content: Buffer;
}

const UTF8_FLAG = 0x0800;
const DEFLATED = 8;
const VERSION = 20;

/** `yyyy-MM-dd HH:mm:ss…` 的本地时间换成 DOS 日期与时间；1980 年之前按 1980-01-01 00:00:00。 */
function dosDateTime(localTime: string): { date: number; time: number } {
  const [year, month, day, hour, minute, second] = (localTime.match(/\d+/g) ?? []).slice(0, 6).map(Number) as number[];
  if (year === undefined || year < 1980) {
    return { date: (1 << 5) | 1, time: 0 };
  }
  return {
    date: ((year - 1980) << 9) | ((month ?? 1) << 5) | (day ?? 1),
    time: ((hour ?? 0) << 11) | ((minute ?? 0) << 5) | Math.floor((second ?? 0) / 2),
  };
}

export function zip(entries: readonly ZipEntry[], localTime: string): Buffer {
  const { date, time } = dosDateTime(localTime);
  const locals: Buffer[] = [];
  const centrals: Buffer[] = [];
  let offset = 0;
  for (const entry of entries) {
    const name = Buffer.from(entry.path, 'utf8');
    const data = deflateRawSync(entry.content);
    const crc = crc32(entry.content);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(VERSION, 4);
    local.writeUInt16LE(UTF8_FLAG, 6);
    local.writeUInt16LE(DEFLATED, 8);
    local.writeUInt16LE(time, 10);
    local.writeUInt16LE(date, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(entry.content.length, 22);
    local.writeUInt16LE(name.length, 26);
    local.writeUInt16LE(0, 28);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(VERSION, 4);
    central.writeUInt16LE(VERSION, 6);
    central.writeUInt16LE(UTF8_FLAG, 8);
    central.writeUInt16LE(DEFLATED, 10);
    central.writeUInt16LE(time, 12);
    central.writeUInt16LE(date, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(data.length, 20);
    central.writeUInt32LE(entry.content.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(offset, 42);
    locals.push(local, name, data);
    centrals.push(central, name);
    offset += local.length + name.length + data.length;
  }
  const directory = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, directory, end]);
}
