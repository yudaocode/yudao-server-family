import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { encodePassword } from './admin-user.service.js';
import { passwordBytes, UserService } from './user.service.js';

/** napi 与 Buffer.from 对孤立代理项写出的替换字符 U+FFFD。 */
const REPLACEMENT = String.fromCharCode(0xfffd);

/**
 * 固定 Java 库（spring-security-crypto 6.5.11，yudao-boot-mini-jdk17 @9be291b8 锁定）默认 BCryptPasswordEncoder 实跑写出的
 * 哈希（强度 10），取自本次运行输出目录 nodejs/bcrypt-java/before-fix 的 java-hashes.tsv 与 surrogate-java-hashes.tsv。
 */
const JAVA_HASHES = {
  admin123: [
    '$2a$10$Fyw2tRzG3MZa3/CjVteISeWqWeTgdKMhI.zlaeAUyZQYTWYILy9oW',
    '$2b$10$2ce5CZ.uS9BKWG8B9FvAZ.i0KRFnuvSCtbB2eMgjhudY6xrkOprLG',
    '$2y$10$2OFqHjze4xGyUflcpdJrv.J1nxt6ERALezibicyJFiekZKAfc3I.u',
  ],
  /** encode("\ud800abcd") */
  loneHigh: '$2a$10$c3w65JXnPcF/8IonNZzswOIUpnQa4B2dcWhn/ySNGTDRPJEgHjQgu',
  /** encode("abcd\udfff") */
  loneLow: '$2a$10$.qTJ0TE9cfpoZU6zkLS4RelX9.RJAdIdhH2N3R8PNy8xPYzYQbNda',
};

const users = new UserService(null as never, null as never, null as never);

describe('passwordBytes（Java String#getBytes(UTF_8)）', () => {
  it('孤立代理项写成 ?，成对的代理项与其它字符照常编码', () => {
    expect(passwordBytes('\ud800abcd').toString('latin1')).toBe('?abcd');
    expect(passwordBytes('abcd\udfff').toString('latin1')).toBe('abcd?');
    expect(passwordBytes('\udc00\ud800').toString('latin1')).toBe('??');
    expect(passwordBytes('\ud800𐀀')).toEqual(Buffer.concat([Buffer.from('?'), Buffer.from('\u{10000}', 'utf8')]));
    expect(passwordBytes('😀密a\u0000')).toEqual(Buffer.from('😀密a\u0000', 'utf8'));
  });
});

describe('BCrypt 与 Java 互认', { timeout: 30_000 }, () => {
  it('校验 Java 写的 $2a$、$2b$、$2y$ 哈希', async () => {
    for (const hash of JAVA_HASHES.admin123) {
      expect(await users.isPasswordMatch('admin123', hash)).toBe(true);
      expect(await users.isPasswordMatch('admin1234', hash)).toBe(false);
    }
  });

  it('含孤立代理项的密码与 Java 一样按 ? 校验，不按 U+FFFD', async () => {
    expect(await users.isPasswordMatch('\ud800abcd', JAVA_HASHES.loneHigh)).toBe(true);
    expect(await users.isPasswordMatch('?abcd', JAVA_HASHES.loneHigh)).toBe(true);
    expect(await users.isPasswordMatch(`${REPLACEMENT}abcd`, JAVA_HASHES.loneHigh)).toBe(false);
    expect(await users.isPasswordMatch('abcd\udfff', JAVA_HASHES.loneLow)).toBe(true);
    expect(await users.isPasswordMatch(`abcd${REPLACEMENT}`, JAVA_HASHES.loneLow)).toBe(false);
  });

  it('写入的哈希为 $2a$10$，含孤立代理项时同样按 ? 哈希', async () => {
    const encoded = await encodePassword('\ud800abcd');
    expect(encoded).toMatch(/^\$2a\$10\$[./0-9A-Za-z]{53}$/);
    expect(await users.isPasswordMatch('?abcd', encoded)).toBe(true);
    expect(await users.isPasswordMatch(`${REPLACEMENT}abcd`, encoded)).toBe(false);
  });

  it('不符合 BCRYPT_PATTERN 的哈希按不匹配处理', async () => {
    expect(await users.isPasswordMatch('admin123', 'admin123')).toBe(false);
    expect(await users.isPasswordMatch('admin123', '$2x$10$Fyw2tRzG3MZa3/CjVteISeWqWeTgdKMhI.zlaeAUyZQYTWYILy9oW')).toBe(false);
  });
});
