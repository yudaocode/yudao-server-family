import { randomUUID } from 'node:crypto';

/** hutool IdUtil#fastSimpleUUID：随机 UUID 去掉连字符（32 位小写十六进制）。 */
export function fastSimpleUuid(): string {
  return randomUUID().replaceAll('-', '');
}
