/** 本地磁盘存储器，对应 Java LocalFileClient。 */
import { randomBytes } from 'node:crypto';
import { constants as fsConstants } from 'node:fs';
import { lstat, mkdir, open, realpath, rename, rm } from 'node:fs/promises';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { validatePath } from '../file-path.js';
import { type FileClient, formatFileUrl, PresignNotSupportedError } from './file-client.js';

/** 路径不存在或某一级不是目录：按文件不存在处理。 */
function isNotFound(error: unknown): boolean {
  const code = (error as NodeJS.ErrnoException | null)?.code;
  return code === 'ENOENT' || code === 'ENOTDIR';
}

/**
 * LocalFileClient：文件写在 basePath 下，同一路径直接覆盖。
 *
 * 路径本身已由 validatePath 限定为不含空段、`.`、`..` 的相对路径。Go 另用 os.Root 拒绝经符号链接走出 basePath；Node
 * 没有等价的 API，这里对已存在的各级目录与目标取 realpath，要求仍在 basePath 的 realpath 之内（检查与使用之间仍有
 * 竞争窗口，nodejs/AGENTS.md 第 13 节）。
 */
export class LocalFileClient implements FileClient {
  constructor(
    readonly id: bigint,
    private readonly basePath: string,
    private readonly domain: string,
  ) {}

  /** basePath 的绝对路径（相对路径按进程工作目录，与 Java toAbsolutePath 相同）。 */
  private base(): string {
    return resolve(this.basePath);
  }

  /** LocalFileClient#getFilePath：路径不合法时报「文件路径不正确」。 */
  private target(path: string): string {
    validatePath(path);
    return join(this.base(), ...path.split('/'));
  }

  /** 已存在的 file 经符号链接解析后必须仍在 basePath 之内。 */
  private async ensureInside(baseReal: string, file: string): Promise<void> {
    const real = await realpath(file);
    const rel = relative(baseReal, real);
    if (rel === '' || (!rel.startsWith(`..${sep}`) && rel !== '..' && !isAbsolute(rel))) {
      return;
    }
    throw new SystemError('文件路径经符号链接越出存储目录');
  }

  /** 逐级检查 target 已存在的祖先目录（含自身）。 */
  private async ensureChainInside(baseReal: string, target: string): Promise<void> {
    const base = this.base();
    const parts = relative(base, target).split(sep);
    let current = base;
    for (const part of parts) {
      current = join(current, part);
      try {
        await lstat(current);
      } catch (error) {
        if (isNotFound(error)) {
          return;
        }
        throw error;
      }
      await this.ensureInside(baseReal, current);
    }
  }

  /**
   * LocalFileClient#upload：自动建父目录，覆盖同名文件。内容先写到同目录的临时文件 `.upload.{随机}.tmp`，写完再改名替换，
   * 写入失败时不留半截文件、原有内容不变（Java 直接截断原文件再写）。
   */
  async upload(content: Buffer, path: string): Promise<string> {
    const target = this.target(path);
    try {
      await mkdir(this.base(), { recursive: true });
    } catch (error) {
      throw new SystemError('创建本地存储目录失败', { cause: error });
    }
    const baseReal = await realpath(this.base());
    const directory = dirname(target);
    await this.ensureChainInside(baseReal, directory);
    try {
      await mkdir(directory, { recursive: true });
    } catch (error) {
      throw new SystemError('创建本地存储目录失败', { cause: error });
    }
    await this.ensureChainInside(baseReal, target);
    let temp: string | null = null;
    try {
      for (let attempt = 0; attempt < 10 && temp === null; attempt++) {
        const name = join(directory, `.upload.${randomBytes(8).toString('hex')}.tmp`);
        try {
          const handle = await open(name, fsConstants.O_WRONLY | fsConstants.O_CREAT | fsConstants.O_EXCL, 0o644);
          temp = name;
          try {
            await handle.writeFile(content);
          } finally {
            await handle.close();
          }
        } catch (error) {
          if ((error as NodeJS.ErrnoException).code !== 'EEXIST') {
            throw error;
          }
        }
      }
      if (temp === null) {
        throw new Error('无法创建临时文件');
      }
      await rename(temp, target);
    } catch (error) {
      if (temp !== null) {
        await rm(temp, { force: true });
      }
      throw new SystemError('写入本地存储失败', { cause: error });
    }
    return formatFileUrl(this.domain, this.id, path);
  }

  /** hutool FileUtil.del：文件或目录（递归）都删除，不存在时不报错。 */
  async delete(path: string): Promise<void> {
    const target = this.target(path);
    let baseReal: string;
    try {
      baseReal = await realpath(this.base());
    } catch (error) {
      if (isNotFound(error)) {
        return;
      }
      throw error;
    }
    await this.ensureChainInside(baseReal, dirname(target));
    await rm(target, { recursive: true, force: true });
  }

  /**
   * LocalFileClient#getStream：不存在、某一级不是目录或不是普通文件（如目录）时为 null。是否普通文件按打开后的句柄判断；
   * O_NONBLOCK 使命名管道等特殊文件打开时不阻塞，随后按不是普通文件返回 null。
   */
  async read(path: string): Promise<Buffer | null> {
    const target = this.target(path);
    let baseReal: string;
    try {
      baseReal = await realpath(this.base());
      await this.ensureChainInside(baseReal, target);
    } catch (error) {
      if (isNotFound(error)) {
        return null;
      }
      throw error;
    }
    let handle;
    try {
      handle = await open(target, fsConstants.O_RDONLY | fsConstants.O_NONBLOCK);
    } catch (error) {
      if (isNotFound(error)) {
        return null;
      }
      throw error;
    }
    try {
      if (!(await handle.stat()).isFile()) {
        return null;
      }
      return await handle.readFile();
    } finally {
      await handle.close();
    }
  }

  presignPut(): Promise<string> {
    return Promise.reject(new PresignNotSupportedError());
  }

  presignGet(): Promise<string> {
    return Promise.reject(new PresignNotSupportedError());
  }
}
