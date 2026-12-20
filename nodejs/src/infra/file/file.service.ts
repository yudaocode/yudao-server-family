/**
 * 文件（FileServiceImpl）。DB 存储器的内容与文件记录在同一事务里写入、删除（Java 没有事务）；LOCAL、FTP、SFTP、S3 的内容与
 * 记录跨资源，没有原子性。
 */
import { createHash } from 'node:crypto';

import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, updateAudit } from '../../framework/db/columns.js';
import { transaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { ErrorCodes } from '../enums/error-code.js';
import { type FileClient } from './client/file-client.js';
import { DbFileClient } from './client/db-file-client.js';
import { FileConfigService } from './file-config.service.js';
import type { FileCreateReqVO, FilePresignedUrlRespVO } from './file.dto.js';
import { FileRepository, type FilePageQuery, type FileRow } from './file.repository.js';
import { extName, getName, isDirectoryValid, validateFileName, validatePath } from './file-path.js';
import { removeUrlQuery } from './file-url.js';
import { DETECT_LIMIT, detect, detectByName, extension, isImage, OCTET_STREAM } from './filetype/filetype.js';

/** FileServiceImpl.ALLOWED_FILE_TYPES：允许上传的文件类型（按内容与文件名识别的结果精确匹配）。 */
const ALLOWED_FILE_TYPES = new Set([
  // 图片
  'image/jpeg',
  'image/png',
  'image/gif',
  'image/webp',
  'image/bmp',
  'image/vnd.microsoft.icon',
  'image/tiff',
  'image/avif',
  'image/heic',
  'image/heif',
  'image/svg+xml',
  // 文档
  'application/pdf',
  'text/plain',
  'text/csv',
  'text/markdown',
  'text/html',
  'application/xhtml+xml',
  'application/xml',
  'application/json',
  'application/epub+zip',
  'message/rfc822',
  'application/vnd.ms-outlook',
  'application/msword',
  'application/vnd.ms-excel',
  'application/vnd.ms-powerpoint',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  // 压缩包
  'application/zip',
  'application/x-rar-compressed',
  'application/x-7z-compressed',
  'application/gzip',
  // 音视频
  'audio/mpeg',
  'audio/vnd.wave',
  'audio/vorbis',
  'audio/ogg',
  'audio/opus',
  'audio/mp4',
  'audio/webm',
  'audio/x-aac',
  'audio/x-flac',
  'audio/amr',
  'audio/x-ms-wma',
  'video/mp4',
  'video/quicktime',
  'video/x-msvideo',
  'video/webm',
  'video/x-ms-wmv',
  'video/x-flv',
  'application/x-matroska',
  'video/x-matroska',
]);

/** FileServiceImpl.ALLOWED_BINARY_EXTENSIONS：识别为 application/octet-stream 时仍允许的扩展名。 */
const ALLOWED_BINARY_EXTENSIONS = new Set(['bin']);

function isAllowedBinaryFile(fileType: string, name: string): boolean {
  if (fileType !== OCTET_STREAM) {
    return false;
  }
  const ext = extName(name);
  return ext !== '' && ALLOWED_BINARY_EXTENSIONS.has(ext.toLowerCase());
}

function isAllowedFileType(fileType: string, name: string): boolean {
  return ALLOWED_FILE_TYPES.has(fileType) || isAllowedBinaryFile(fileType, name);
}

/** FileServiceImpl#validateFileType：只按文件名识别类型，必须允许上传。 */
export function validateFileType(name: string): string {
  const fileType = detectByName(name);
  if (!isAllowedFileType(fileType, name)) {
    throw exception(ErrorCodes.FILE_TYPE_NOT_ALLOWED);
  }
  return fileType;
}

/**
 * FileServiceImpl#validateContentType：识别出的类型必须允许上传；文件名带扩展名时按扩展名识别的类型也必须允许上传，
 * 且图片与 .bin 的扩展名类型必须与内容类型一致。
 */
export function validateContentType(fileType: string, name: string): void {
  const nameType = extName(name) !== '' ? validateFileType(name) : '';
  if (!isAllowedFileType(fileType, name) || ((isImage(nameType) || isAllowedBinaryFile(nameType, name)) && fileType !== nameType)) {
    throw exception(ErrorCodes.FILE_TYPE_NOT_ALLOWED);
  }
}

/** 文件名没有扩展名时，按类型补上 Tika 登记的第一个扩展名（取不到时不补）。 */
export function appendExtension(name: string, fileType: string): string {
  return extName(name) !== '' ? name : name + extension(fileType);
}

/**
 * FileServiceImpl#generateUploadPath：`[目录/]yyyyMMdd/文件名`（日期按服务时区；基线不加时间戳后缀），同一天同名上传得到
 * 同一路径。
 */
export function generateUploadPath(name: string, directory: string, clock: ZoneClock, now: Date = new Date()): string {
  validateFileName(name);
  validatePath(name);
  if (!isDirectoryValid(directory)) {
    throw exception(ErrorCodes.FILE_PATH_INVALID);
  }
  const date = clock.format(now).slice(0, 10).replaceAll('-', '');
  const path = `${date}/${name}`;
  return directory === '' ? path : `${directory}/${path}`;
}

/** 上传的文件：name 是原文件名（可为空串）。 */
export interface Upload {
  name: string;
  content: Buffer;
}

@Injectable()
export class FileService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(FileRepository) private readonly repository: FileRepository,
    @Inject(FileConfigService) private readonly configs: FileConfigService,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /**
   * FileServiceImpl#createFile(InputStream, ...)：不信任客户端的类型，按内容头部与文件名识别，校验后写入主配置的存储器并
   * 登记 infra_file，返回访问 URL。原文件名为空时按内容的 SHA-256 命名。
   */
  async createFile(operator: bigint | null, upload: Upload, directory: string): Promise<string> {
    let name = upload.name;
    validateFileName(name);
    const content = upload.content;
    if (content.length === 0) {
      throw exception(ErrorCodes.FILE_IS_EMPTY);
    }
    if (name === '') {
      name = createHash('sha256').update(content).digest('hex');
    }
    const fileType = detect(content.subarray(0, DETECT_LIMIT), name);
    validateContentType(fileType, name);
    name = appendExtension(name, fileType);
    const path = generateUploadPath(name, directory, this.clock);
    const client = await this.configs.getMasterFileClient();
    const values: Record<string, unknown> = {
      config_id: client.id,
      name,
      path,
      type: fileType,
      size: BigInt(content.length),
    };
    return this.saveFile(client, content, values, operator);
  }

  /**
   * 写入内容并登记文件记录，返回存储器给的访问 URL：
   * - DB 存储器：在同一事务里插入内容与记录，任一失败都不留下内容行（Java 分两次提交）；
   * - LOCAL、FTP、SFTP、S3：先写入存储器，再登记记录。两者跨资源，登记失败时新内容留在存储器里（同路径覆盖时旧内容已被
   *   替换），与 Java 相同（共用用例 RegistrationFailureKeepsObjectTest 按这个语义断言）；不做删除或恢复的补偿：同一天同名
   *   上传写到同一路径，多条记录可以指向同一个对象，盲删会删掉别的记录引用的内容。
   */
  private async saveFile(client: FileClient, content: Buffer, values: Record<string, unknown>, operator: bigint | null): Promise<string> {
    const path = values.path as string;
    const audit = insertAudit(this.clock.format(new Date()), operator);
    if (client instanceof DbFileClient) {
      return transaction(this.dataSource, async (manager) => {
        const url = await client.inTransaction(manager).upload(content, path, values.type as string, operator);
        await this.repository.insert(manager, { ...values, url, ...audit });
        return url;
      });
    }
    const url = await client.upload(content, path, values.type as string, operator);
    await this.repository.insert(this.manager, { ...values, url, ...audit });
    return url;
  }

  /**
   * FileServiceImpl#presignPutUrl：校验路径与文件名类型后取主配置的预签名上传地址与访问地址。只有 S3 支持预签名，DB、LOCAL、
   * FTP、SFTP 按系统异常返回。
   */
  async presignPutUrl(name: string, directory: string): Promise<FilePresignedUrlRespVO> {
    const path = generateUploadPath(name, directory, this.clock);
    validateFileType(name);
    const client = await this.configs.getMasterFileClient();
    const uploadUrl = await client.presignPut(path);
    const url = await client.presignGet(path);
    return { configId: client.id, uploadUrl, url, path };
  }

  /**
   * FileServiceImpl#createFile(FileCreateReqVO)：前端直传后登记文件。路径与原文件名的类型必须一致且允许上传，类型以服务端
   * 识别的为准；URL 去掉查询串与片段。不校验配置编号与大小。
   */
  async createFileRecord(operator: bigint | null, req: FileCreateReqVO): Promise<bigint> {
    const path = req.path!;
    const name = req.name!;
    validatePath(path);
    validateFileName(name);
    const fileType = validateFileType(name);
    const pathType = validateFileType(getName(path));
    if (fileType !== pathType) {
      throw exception(ErrorCodes.FILE_TYPE_NOT_ALLOWED);
    }
    const url = removeUrlQuery(req.url!);
    return this.repository.insert(this.manager, {
      config_id: req.configId,
      name,
      path,
      url,
      type: fileType,
      size: req.size,
      ...insertAudit(this.clock.format(new Date()), operator),
    });
  }

  /** FileServiceImpl#getFile：不存在时报「文件不存在」。 */
  getFile(id: bigint): Promise<FileRow> {
    return this.validateFileExists(id);
  }

  /** FileMapper#selectPage。 */
  getFilePage(req: FilePageQuery): Promise<PageResult<FileRow>> {
    return this.repository.selectPage(this.manager, this.clock, req);
  }

  /** FileServiceImpl#deleteFile：删除存储器里的文件与记录；路径不合法时拒绝，避免误删。 */
  async deleteFile(operator: bigint | null, id: bigint): Promise<void> {
    const file = await this.validateFileExists(id);
    const clients = await this.contentClients([file]);
    await this.deleteFiles(operator, [file], clients, [id]);
  }

  /**
   * FileServiceImpl#deleteFileList：先 selectByIds（空集合时 `IN ()`，按系统异常），删除存储器里的文件，再批量逻辑删除；
   * 不存在的编号忽略。先校验全部文件的路径与存储配置再删除，任一不通过时什么都不删（Java 逐个删到出错为止）。
   */
  async deleteFileList(operator: bigint | null, ids: readonly bigint[], empty: boolean): Promise<void> {
    if (empty) {
      throw new SystemError('FileMapper#selectByIds 的编号集合为空（IN ()）');
    }
    const files = await this.repository.selectByIds(this.manager, this.clock, ids);
    const clients = await this.contentClients(files);
    await this.deleteFiles(operator, files, clients, ids);
  }

  /** 按顺序校验每个文件的路径与配置编号，取各自配置的存储器（同一配置只取一次）。 */
  private async contentClients(files: readonly FileRow[]): Promise<Map<bigint, FileClient>> {
    const clients = new Map<bigint, FileClient>();
    for (const file of files) {
      validatePath(file.path);
      if (file.configId === null) {
        // Java 以 null 取缓存的客户端时 NPE
        throw new SystemError('文件记录没有配置编号');
      }
      if (!clients.has(file.configId)) {
        clients.set(file.configId, await this.configs.getFileClient(file.configId));
      }
    }
    return clients;
  }

  /**
   * 在一个事务里逻辑删除编号为 ids 的记录并删除 files 的存储内容：DB 存储器的内容行同在事务里，一起提交或回滚；其它存储器
   * （LOCAL、FTP、SFTP、S3）的内容在库里的部分都成功后、提交前逐个删除，删除失败（如 SFTP 的文件已不存在）时库里的改动回滚、
   * 记录保留，已删的外部内容不恢复。
   */
  private async deleteFiles(
    operator: bigint | null,
    files: readonly FileRow[],
    clients: ReadonlyMap<bigint, FileClient>,
    ids: readonly bigint[],
  ): Promise<void> {
    await transaction(this.dataSource, async (manager) => {
      await this.repository.deleteByIds(manager, ids, updateAudit(this.clock.format(new Date()), operator));
      const external: Array<[FileClient, string]> = [];
      for (const file of files) {
        const client = clients.get(file.configId!)!;
        if (client instanceof DbFileClient) {
          await client.inTransaction(manager).delete(file.path);
        } else {
          external.push([client, file.path]);
        }
      }
      for (const [client, path] of external) {
        await client.delete(path);
      }
    });
  }

  /** FileServiceImpl#getFileContent：校验路径后读取该配置下的文件，不存在时为 null。 */
  async readFile(configId: bigint, path: string): Promise<Buffer | null> {
    validatePath(path);
    const client = await this.configs.getFileClient(configId);
    return client.read(path);
  }

  /** FileMapper#selectByConfigIdAndPath：同一路径有多条记录时取编号最大的一条。 */
  getFileByConfigIdAndPath(configId: bigint, path: string): Promise<FileRow | null> {
    return this.repository.selectByConfigIdAndPath(this.manager, this.clock, configId, path);
  }

  private async validateFileExists(id: bigint): Promise<FileRow> {
    const found = await this.repository.selectById(this.manager, this.clock, id);
    if (found === null) {
      throw exception(ErrorCodes.FILE_NOT_EXISTS);
    }
    return found;
  }
}
