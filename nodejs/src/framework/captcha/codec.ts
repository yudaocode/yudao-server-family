/**
 * 验证码的随机数、AES 与坐标解析，按 AJ-Captcha 2.0.0 的 AESUtil、PointVO#parse、JsonUtil#parseArray 实现。
 */
import { createCipheriv, createDecipheriv, randomInt as cryptoRandomInt } from 'node:crypto';

import { isBlank, javaTrim } from '../common/util/string/string.js';

const KEY_CHARS = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';

/** [0, n) 的随机整数；n <= 0 时为 0。 */
export function randomInt(n: number): number {
  return n <= 0 ? 0 : cryptoRandomInt(n);
}

/** [min, max) 的随机整数；max <= min 时返回 min。 */
export function randomRange(min: number, max: number): number {
  return max <= min ? min : min + randomInt(max - min);
}

/** AESUtil.getKey()：16 个字母数字字符。 */
export function generateKey(): string {
  let key = '';
  for (let i = 0; i < 16; i++) {
    key += KEY_CHARS[randomInt(KEY_CHARS.length)];
  }
  return key;
}

/** AESUtil 的失败（Java 抛出的异常文案作为 repMsg）。 */
export class AesError extends Error {}

function cipherName(key: Buffer): string {
  switch (key.length) {
    case 16:
      return 'aes-128-ecb';
    case 24:
      return 'aes-192-ecb';
    case 32:
      return 'aes-256-ecb';
    default:
      throw new AesError(`Invalid AES key length: ${key.length} bytes`);
  }
}

/** AESUtil.aesEncrypt：AES/ECB/PKCS5Padding 后标准 Base64；key 为空白时原样返回。 */
export function encrypt(plain: string, key: string): string {
  if (isBlank(key)) {
    return plain;
  }
  const keyBytes = Buffer.from(key, 'utf8');
  const cipher = createCipheriv(cipherName(keyBytes), keyBytes, null);
  return Buffer.concat([cipher.update(plain, 'utf8'), cipher.final()]).toString('base64');
}

/** AESUtil.aesDecrypt：key 为空白时原样返回；密文为空串时返回 null（Java 返回 null）。 */
export function decrypt(encrypted: string, key: string): string | null {
  if (isBlank(key)) {
    return encrypted;
  }
  if (encrypted === '') {
    return null;
  }
  const keyBytes = Buffer.from(key, 'utf8');
  const name = cipherName(keyBytes);
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(encrypted) || encrypted.length % 4 === 1) {
    throw new AesError('Illegal base64 character');
  }
  const data = Buffer.from(encrypted, 'base64');
  if (data.length === 0 || data.length % 16 !== 0) {
    throw new AesError('Input length must be multiple of 16 when decrypting with padded cipher');
  }
  try {
    const decipher = createDecipheriv(name, keyBytes, null);
    return Buffer.concat([decipher.update(data), decipher.final()]).toString('utf8');
  } catch {
    throw new AesError(
      'Given final block not properly padded. Such issues can arise if a bad key is used during decryption.',
    );
  }
}

/** 坐标点，对应 AJ PointVO。 */
export interface Point {
  secretKey: string;
  x: number;
  y: number;
}

/** PointVO#toJsonString：{"secretKey":"%s","x":%d,"y":%d}。 */
export function pointJson(point: Point): string {
  return `{"secretKey":"${point.secretKey}","x":${point.x},"y":${point.y}}`;
}

const INT_MAX = 2147483647;
const INT_MIN = -2147483648;

/** Java Double.valueOf(s).intValue()：去掉首尾空白，向零截断，越界饱和，NaN 为 0；不是数字时为 null。 */
export function javaDoubleInt(value: string): number | null {
  let text = javaTrim(value);
  if (text.length > 0 && 'dDfF'.includes(text[text.length - 1] ?? '')) {
    text = text.slice(0, -1);
  }
  let parsed: number;
  switch (text) {
    case 'NaN':
    case '+NaN':
    case '-NaN':
      return 0;
    case 'Infinity':
    case '+Infinity':
      return INT_MAX;
    case '-Infinity':
      return INT_MIN;
    default:
      if (!/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(text)) {
        return null;
      }
      parsed = Number(text);
  }
  if (Number.isNaN(parsed)) {
    return 0;
  }
  if (parsed >= INT_MAX) {
    return INT_MAX;
  }
  if (parsed <= INT_MIN) {
    return INT_MIN;
  }
  return Math.trunc(parsed);
}

/** Java String#split（正则为单个普通字符）：去掉末尾的空串。 */
export function javaSplit(text: string, separator: string): string[] {
  const parts = text.split(separator);
  while (parts.length > 1 && parts[parts.length - 1] === '') {
    parts.pop();
  }
  if (parts.length === 1 && parts[0] === '' && text !== '') {
    return [];
  }
  return parts;
}

/**
 * PointVO#parse：手写的宽松解析（replaceFirst、按 `,` 与 `:` 拆分，缺 x、y 时取 0）；格式不对时为 null
 * （Java JsonUtil.parseObject 捕获异常后返回 null）。
 */
export function parsePoint(input: string): Point | null {
  const text = input.replace(',{', '{').replace('{', '').replace('}', '').replaceAll('"', '');
  const point: Point = { secretKey: '', x: 0, y: 0 };
  let x: string | null = null;
  let y: string | null = null;
  for (const item of javaSplit(text, ',')) {
    const parts = javaSplit(item, ':');
    if (parts.length < 2) {
      return null;
    }
    const value = parts[1] ?? '';
    switch (parts[0]) {
      case 'x':
        x = value;
        break;
      case 'y':
        y = value;
        break;
      case 'secretKey':
        point.secretKey = value;
        break;
    }
  }
  if (x !== null) {
    const parsed = javaDoubleInt(x);
    if (parsed === null) {
      return null;
    }
    point.x = parsed;
  }
  if (y !== null) {
    const parsed = javaDoubleInt(y);
    if (parsed === null) {
      return null;
    }
    point.y = parsed;
  }
  return point;
}

/** JsonUtil#parseArray：去掉第一个 [ 与 ]，按 } 拆分逐个解析；解析失败的元素为 null。 */
export function parsePoints(input: string): Array<Point | null> {
  const text = input.replace('[', '').replace(']', '');
  return javaSplit(text, '}').map((item) => parsePoint(item));
}
