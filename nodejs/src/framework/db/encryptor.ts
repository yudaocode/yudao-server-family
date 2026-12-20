/**
 * 加密字段（yudao EncryptTypeHandler，hutool `AES`）：AES/ECB/PKCS5Padding，密钥为 mybatis-plus.encryptor.password 的
 * UTF-8 字节（16、24、32 字节）。写库为标准 Base64（带 `=`），读库按 hutool `SecureUtil.decode` 识别十六进制或 Base64。
 */
import { createCipheriv, createDecipheriv } from 'node:crypto';

import { SystemError } from '../common/exception/service-exception.js';

/** Java mybatis-plus.encryptor.password 的默认值。 */
export const DEFAULT_ENCRYPTOR_PASSWORD = 'XDV71a+xqStEA3WH';

const HEX = /^[a-fA-F0-9]+$/;

/** hutool Base64Decoder.DECODE_TABLE：同时认标准与 URL 安全字母表，`=` 为 -2，其它为 -1；只覆盖到 'z'（0x7a）。 */
const DECODE_TABLE: readonly number[] = (() => {
  const table = new Array<number>(0x7b).fill(-1);
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
  for (let i = 0; i < alphabet.length; i++) {
    table[alphabet.charCodeAt(i)] = i;
  }
  table[0x2b] = 62; // +
  table[0x2d] = 62; // -
  table[0x2f] = 63; // /
  table[0x5f] = 63; // _
  table[0x3d] = -2; // =
  return table;
})();

const PADDING = -2;

/**
 * hutool 5.8.48 Base64Decoder#decode：跳过表外与 `=` 等无效字节（Java 的负字节即 0x80 以上），每 4 个有效字符一组，
 * 不足时按填充处理；0x7b 到 0x7f 的字节超出解码表，Java 抛 ArrayIndexOutOfBoundsException（这里按系统异常）。
 */
export function hutoolBase64Decode(input: Buffer): Buffer {
  let pos = 0;
  const next = (): number => {
    while (pos < input.length) {
      const b = input[pos++]!;
      if (b < 0x80) {
        if (b >= DECODE_TABLE.length) {
          throw new SystemError(`Base64 解码表不含字节 0x${b.toString(16).padStart(2, '0')}`);
        }
        const decoded = DECODE_TABLE[b]!;
        if (decoded > -1) {
          return decoded;
        }
      }
    }
    return PADDING;
  };
  const out: number[] = [];
  while (pos < input.length) {
    const s0 = next();
    const s1 = next();
    const s2 = next();
    const s3 = next();
    if (s1 !== PADDING) {
      out.push(((s0 << 2) | (s1 >> 4)) & 0xff);
    }
    if (s2 !== PADDING) {
      out.push((((s1 & 0xf) << 4) | (s2 >> 2)) & 0xff);
    }
    if (s3 !== PADDING) {
      out.push((((s2 & 3) << 6) | s3) & 0xff);
    }
  }
  return Buffer.from(out);
}

export class Encryptor {
  private readonly algorithm: string;
  private readonly key: Buffer;

  /** 密钥长度只能是 16、24、32 字节。Java 在第一次读写加密字段时才构造，长度不对时那次读写报错；Node 在启动时检查（同 Go）。 */
  constructor(password: string) {
    const key = Buffer.from(password, 'utf8');
    if (![16, 24, 32].includes(key.length)) {
      throw new Error(`字段加密的密钥只能是 16、24、32 字节，实际 ${key.length} 字节`);
    }
    this.key = key;
    this.algorithm = `aes-${key.length * 8}-ecb`;
  }

  /** AES#encryptBase64：明文按 UTF-8，PKCS5 填充，标准 Base64。 */
  encryptBase64(plain: string): string {
    const cipher = createCipheriv(this.algorithm, this.key, null);
    return Buffer.concat([cipher.update(plain, 'utf8'), cipher.final()]).toString('base64');
  }

  /**
   * AES#decryptStr：全是十六进制字符时按十六进制（奇数位前补 0），否则按 hutool Base64Decoder；解密结果按 UTF-8 解释。
   * 密文不合法、填充错误时按系统异常（Java 抛 CryptoException 等）。
   */
  decryptStr(value: string): string {
    let data: Buffer;
    if (HEX.test(value)) {
      data = Buffer.from(value.length % 2 === 1 ? `0${value}` : value, 'hex');
    } else {
      data = hutoolBase64Decode(Buffer.from(value, 'utf8'));
    }
    if (data.length === 0) {
      return '';
    }
    try {
      const decipher = createDecipheriv(this.algorithm, this.key, null);
      return Buffer.concat([decipher.update(data), decipher.final()]).toString('utf8');
    } catch (error) {
      throw new SystemError('加密字段解密失败', { cause: error });
    }
  }
}
