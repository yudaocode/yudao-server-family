/**
 * 地区与 IP 归属地（Java yudao-spring-boot-starter-biz-ip 的 AreaUtils、IPUtils），同 Go `framework/ip`。
 *
 * area.csv（地区树）与 ip2region.xdb（ip2region v2 格式，只含 IPv4，区域字段是地区编号）原样取自 Java 基线 9be291b8 的
 * resources，放在 `resources/ip/`（来源与许可见同目录 NOTICE），第一次使用时加载。
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { SystemError } from '../common/exception/service-exception.js';
import { javaTrim } from '../common/util/string/string.js';
import { javaParseInteger } from '../web/json/json-decode.js';
import { AreaType } from './enums/area-type.js';

/** 全球（Area.ID_GLOBAL）。 */
export const ID_GLOBAL = 0;
/** 中国（Area.ID_CHINA）。 */
export const ID_CHINA = 1;
/** AreaTypeEnum 的取值个数（国家、省份、城市、地区），format 用它防止死循环。 */
const AREA_TYPE_COUNT = Object.keys(AreaType).length;

const RESOURCES = new URL('../../../resources/ip/', import.meta.url);

/** 一个地区节点。children 按 area.csv 的行序。 */
export interface Area {
  readonly id: number;
  readonly name: string;
  readonly type: number;
  parent: Area | null;
  readonly children: Area[];
}

let areas: Map<number, Area> | null = null;
let xdb: Buffer | null = null;

function parseCsvInt(text: string): number {
  const value = javaParseInteger(text, -2147483648n, 2147483647n);
  if (value === null) {
    throw new Error(`area.csv 的编号不是整数：${text}`);
  }
  return Number(value);
}

function loadAreas(): Map<number, Area> {
  if (areas !== null) {
    return areas;
  }
  const loaded = new Map<number, Area>([[ID_GLOBAL, { id: ID_GLOBAL, name: '全球', type: 0, parent: null, children: [] }]]);
  const links: Array<[number, number]> = [];
  const lines = readFileSync(fileURLToPath(new URL('area.csv', RESOURCES)), 'utf8').split('\n');
  for (const raw of lines.slice(1)) {
    // 第一行是表头
    const line = raw.endsWith('\r') ? raw.slice(0, -1) : raw;
    if (line === '') {
      continue;
    }
    const fields = line.split(',');
    const id = parseCsvInt(fields[0] ?? '');
    loaded.set(id, { id, name: fields[1] ?? '', type: parseCsvInt(fields[2] ?? ''), parent: null, children: [] });
    links.push([id, parseCsvInt(fields[3] ?? '')]);
  }
  // 第二遍按行序建立父子关系（Area 没有 parentId 字段）
  for (const [id, parentId] of links) {
    const area = loaded.get(id)!;
    const parent = loaded.get(parentId);
    if (parent === undefined || parent === area) {
      throw new Error(`area.csv：${id} 的父节点 ${parentId} 不合法`);
    }
    area.parent = parent;
    parent.children.push(area);
  }
  areas = loaded;
  return loaded;
}

/** AreaUtils#getArea：不存在为 null。 */
export function getArea(id: number): Area | null {
  return loadAreas().get(id) ?? null;
}

/** AreaUtils#format(id)：自下而上用空格连接名称，父节点是全球或中国时停止，最多 4 级；地区不存在时为 null。 */
export function formatArea(id: number): string | null {
  let area = getArea(id);
  if (area === null) {
    return null;
  }
  const names: string[] = [];
  for (let i = 0; i < AREA_TYPE_COUNT; i++) {
    names.unshift(area.name);
    area = area.parent;
    if (area === null || area.id === ID_GLOBAL || area.id === ID_CHINA) {
      break;
    }
  }
  return names.join(' ');
}

// ========== ip2region v2 XDB（ip2region 2.7.0 Searcher） ==========

const HEADER_LENGTH = 256;
const VECTOR_INDEX_COLS = 256;
const VECTOR_INDEX_SIZE = 8;
const SEGMENT_INDEX_SIZE = 14;

/** 查询失败：消息为 Java 对应异常的文案，kind 是 Java 的异常类型（Java 由 GlobalExceptionHandler 按系统异常处理）。 */
export class IpLookupError extends SystemError {
  constructor(
    readonly kind: 'Exception' | 'NumberFormatException',
    message: string,
  ) {
    super(message);
  }
}

function numberFormat(text: string): IpLookupError {
  return new IpLookupError('NumberFormatException', `For input string: "${text}"`);
}

function parseJavaInt(text: string): number | null {
  const value = javaParseInteger(text, -2147483648n, 2147483647n);
  return value === null ? null : Number(value);
}

/**
 * IPUtils#getAreaId(String)：按 Java String#trim 去掉首尾不大于 U+0020 的字符（U+00A0、U+2003 等保留），经
 * Searcher#search(String) 查到区域字段后按 Integer#parseInt 解析。IP 不合法（含 IPv6）、查不到或区域不是整数时抛
 * {@link IpLookupError}。
 */
export function getAreaId(ip: string): number {
  const region = search(checkIp(javaTrim(ip)));
  if (region === null) {
    throw new IpLookupError('NumberFormatException', 'ip2region 查不到该 IP 的区域：Cannot parse null string');
  }
  const id = parseJavaInt(region);
  if (id === null) {
    throw numberFormat(region);
  }
  return id;
}

const SHIFT_INDEX = [24n, 16n, 8n, 0n];

/**
 * Searcher#checkIP：按 `.` 拆分（String#split 丢弃末尾的空串），必须是 4 段；每段按 Integer#parseInt 解析，大于 255
 * 报错，负数不拦截（按 long 左移后截取低 32 位）。
 */
function checkIp(ip: string): number {
  const parts = ip.split('.');
  if (parts.length > 1) {
    while (parts.length > 0 && parts[parts.length - 1] === '') {
      parts.pop();
    }
  }
  if (parts.length !== 4) {
    throw new IpLookupError('Exception', `invalid ip address \`${ip}\``);
  }
  let value = 0n;
  parts.forEach((part, i) => {
    const n = parseJavaInt(part);
    if (n === null) {
      throw numberFormat(part);
    }
    if (n > 255) {
      throw new IpLookupError('Exception', `ip part \`${part}\` should be less then 256`);
    }
    value |= BigInt(n) << SHIFT_INDEX[i]!;
  });
  return Number(value & 0xffffffffn);
}

/** Searcher#search(long)：按向量索引定位段索引区间，再二分查找；找不到时为 null。 */
function search(ip: number): string | null {
  xdb ??= readFileSync(fileURLToPath(new URL('ip2region.xdb', RESOURCES)));
  const il0 = (ip >>> 24) & 0xff;
  const il1 = (ip >>> 16) & 0xff;
  const index = HEADER_LENGTH + il0 * VECTOR_INDEX_COLS * VECTOR_INDEX_SIZE + il1 * VECTOR_INDEX_SIZE;
  const start = xdb.readInt32LE(index);
  const end = xdb.readInt32LE(index + 4);
  let low = 0;
  let high = Math.trunc((end - start) / SEGMENT_INDEX_SIZE);
  while (low <= high) {
    const middle = (low + high) >> 1;
    const offset = start + middle * SEGMENT_INDEX_SIZE;
    if (ip < xdb.readUInt32LE(offset)) {
      high = middle - 1;
    } else if (ip > xdb.readUInt32LE(offset + 4)) {
      low = middle + 1;
    } else {
      const length = xdb.readUInt16LE(offset + 8);
      const pointer = xdb.readUInt32LE(offset + 10);
      return xdb.toString('utf8', pointer, pointer + length);
    }
  }
  return null;
}
