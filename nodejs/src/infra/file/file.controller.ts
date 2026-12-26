import { ApiBody, ApiConsumes, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Req, Res } from '@nestjs/common';
import type { Request, Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { invalidParam, SystemError } from '../../framework/common/exception/service-exception.js';
import { getLogger } from '../../framework/config/logger.js';
import { fileParamType, formFile, MULTIPART_FILE_TYPE } from '../../framework/web/binding/multipart.js';
import { allParameterValues } from '../../framework/web/binding/params.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { type ParamSource, requiredLong, SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { ApiFile } from '../../framework/web/openapi-response.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { FileCreateReqVO, type FilePresignedUrlRespVO, fileResp, type FileRespVO } from './file.dto.js';
import { FileService } from './file.service.js';
import { getName, isDirectoryValid } from './file-path.js';
import { decodeUrlPath, encodeUrlPathSegment } from './file-url.js';
import { DETECT_LIMIT, detect, isImage, isScriptable } from './filetype/filetype.js';

const logger = getLogger('file');

/** 路径变量按 `@PathVariable Long` 转换：失败时的文案与同名请求参数相同。 */
function pathVariable(name: string, value: string | undefined): ParamSource {
  const values = value === undefined ? [] : [value];
  return { all: (key) => (key === name ? values : []), raw: (key) => (key === name ? values : []), names: () => [name] };
}

/**
 * FileTypeUtils#buildFallbackFilename：空时为 download；逐个 UTF-16 字符处理，`"` 与 `\` 前加 `\`，可打印 ASCII 原样，
 * 其余换成 `_`（增补平面字符是两个 `_`）。
 */
export function fallbackFilename(filename: string): string {
  if (filename === '') {
    return 'download';
  }
  let result = '';
  for (let i = 0; i < filename.length; i++) {
    const ch = filename.charCodeAt(i);
    if (ch === 0x22 || ch === 0x5c) {
      result += `\\${filename[i]}`;
    } else if (ch >= 0x20 && ch <= 0x7e) {
      result += filename[i];
    } else {
      result += '_';
    }
  }
  return result;
}

/** FileTypeUtils#buildContentDisposition：`类型;filename="退化文件名";filename*=UTF-8''编码文件名`（分号后没有空格）。 */
export function contentDisposition(dispositionType: string, filename: string): string {
  return `${dispositionType};filename="${fallbackFilename(filename)}";filename*=UTF-8''${encodeUrlPathSegment(filename)}`;
}

/** CharacterEncodingFilter 已有 charset 参数时不重复追加 UTF-8。 */
export function responseContentType(mimeType: string): string {
  return /;\s*charset\s*=/i.test(mimeType) ? mimeType : `${mimeType};charset=UTF-8`;
}

/**
 * FileTypeUtils#writeAttachment：类型按头部内容与文件名识别，内容本身是 SVG、HTML、XML 等可执行脚本的类型时以内容为准；
 * 普通图片 inline，其它 attachment，可执行脚本的类型另加 `Content-Security-Policy: sandbox`。不设 Accept-Ranges，不支持
 * Range（带 Range 也返回完整内容）。
 */
export function attachmentHeaders(filename: string, content: Buffer): Record<string, string> {
  const head = content.subarray(0, DETECT_LIMIT);
  let mimeType = detect(head, filename);
  const contentType = detect(head, null);
  if (!isScriptable(mimeType) && isScriptable(contentType)) {
    mimeType = contentType;
  }
  const headers: Record<string, string> = { 'Content-Type': mimeType, 'X-Content-Type-Options': 'nosniff' };
  if (isImage(mimeType) && !isScriptable(mimeType)) {
    headers['Content-Disposition'] = contentDisposition('inline', filename);
  } else {
    headers['Content-Disposition'] = contentDisposition('attachment', filename);
    if (isScriptable(mimeType)) {
      headers['Content-Security-Policy'] = 'sandbox';
    }
  }
  return headers;
}

/** Spring 绑定对象字段时没有可用转换器的错误。 */
function inconvertible(property: string, source: string, target: string): Error {
  const types = `value of type '${source}' to required type '${target}'`;
  return invalidParam(
    `Failed to convert property ${types} for property '${property}'; ` +
      `Cannot convert ${types} for property '${property}': no matching editors or conversion strategy found`,
  );
}

/**
 * FileUploadReqVO 的绑定错误，没有时为 null：`file` 只传成文本、`directory` 传成文件都是类型错误，先于 `@Valid`。
 * 文本参数按名称排序先绑定，文件部件在后并替换同名文本，所以 `directory` 同时有文本时它的错误在 `file` 之前。
 */
function uploadBindError(request: Request): Error | null {
  const texts = formFile(request, 'file') === null ? allParameterValues(request, 'file').length : 0;
  const source = fileParamType(request, 'directory');
  if (texts > 0 && (source === null || allParameterValues(request, 'directory').length === 0)) {
    return inconvertible('file', texts > 1 ? 'java.lang.String[]' : 'java.lang.String', 'org.springframework.web.multipart.MultipartFile');
  }
  if (source === null) {
    return null;
  }
  return source === MULTIPART_FILE_TYPE
    ? inconvertible('directory', source, 'java.lang.String')
    : invalidParam(
        `Failed to convert property value of type '${source}' to required type 'java.lang.String' for property 'directory'; ` +
          `Failed to convert from type [${source}<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]`,
      );
}

/**
 * /app-api/infra/file 的三个接口（上传、预签名、登记）需要会员令牌，首版没有会员登录，不登记：匿名 401、管理员令牌按用户
 * 类型不符 403，与 Java 的响应相同。
 */
@Controller()
export class FileController {
  constructor(@Inject(FileService) private readonly files: FileService) {}

  /** FileController#uploadFile：FileUploadReqVO 按表单绑定（file 必填，directory 须是合法目录）。 */
  @ApiConsumes('multipart/form-data')
  @ApiBody({ schema: { type: 'object', required: ['file'], properties: { file: { type: 'string', format: 'binary' }, directory: { type: 'string' } } } })
  @ApiQuery({ name: 'directory', type: 'string', required: false })
  @Route('POST', '/infra/file/upload', AUTHENTICATED)
  async uploadFile(@Ctx() ctx: WebContext, @Req() request: Request): Promise<CommonResult<string>> {
    const bindError = uploadBindError(request);
    if (bindError !== null) {
      throw bindError;
    }
    const file = formFile(request, 'file');
    if (file === null) {
      throw invalidParam('文件附件不能为空');
    }
    const directory = ctx.optionalString('directory') ?? '';
    if (!isDirectoryValid(directory)) {
      throw invalidParam('文件目录不正确');
    }
    return success(await this.files.createFile(ctx.client().operator, { name: file.filename, content: file.content }, directory));
  }

  @ApiQuery({ name: 'name', type: 'string' })
  @ApiQuery({ name: 'directory', type: 'string', required: false })
  @Route('GET', '/infra/file/presigned-url', AUTHENTICATED)
  async getFilePresignedUrl(@Ctx() ctx: WebContext): Promise<CommonResult<FilePresignedUrlRespVO>> {
    const name = ctx.requiredString('name');
    const directory = ctx.optionalString('directory') ?? '';
    return success(await this.files.presignPutUrl(name, directory));
  }

  @ApiBody({ type: FileCreateReqVO })
  @Route('POST', '/infra/file/create', AUTHENTICATED)
  async createFile(@Ctx() ctx: WebContext, @JsonBody(FileCreateReqVO) req: FileCreateReqVO): Promise<CommonResult<bigint>> {
    return success(await this.files.createFileRecord(ctx.client().operator, req));
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/file/get', requirePermission('infra:file:query'))
  async getFile(@Ctx() ctx: WebContext): Promise<CommonResult<FileRespVO>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    return success(fileResp(await this.files.getFile(id)));
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/file/delete', requirePermission('infra:file:delete'))
  async deleteFile(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.files.deleteFile(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/file/delete-list', requirePermission('infra:file:delete'))
  async deleteFileList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.files.deleteFileList(ctx.client().operator, ids.values, ids.empty);
    return success(true);
  }

  /**
   * FileController#getFileContent：免登录、忽略租户，另由 Infra SecurityConfiguration 按路径 `/admin-api/infra/file/*\/get/**`
   * 放行、不限方法（HEAD 同样免登录）。路径取原始请求 URI 里第一个 `/get/` 之后的部分，按 HttpUtils#decodeUrlPath 解码
   * （`+` 保持字面）。路径不合法返回「文件路径不正确」；文件不存在返回 HTTP 404、空响应体；否则按 writeAttachment 输出。
   *
   * Express 的 `*path` 至少匹配一个字符：`/{configId}/get` 与 `/{configId}/get/` 由 {@link getFileContentWithoutPath} 处理。
   */
  @ApiFile('*/*')
  @Route('GET', '/infra/file/:configId/get/*path', { permitAll: true, pathPermitAll: true, tenantIgnore: true })
  async getFileContent(@Req() request: Request, @Res() response: Response): Promise<void> {
    const configId = requiredLong(pathVariable('configId', request.params.configId as string | undefined), 'configId');
    const requestUri = request.originalUrl.split('?', 1)[0] ?? '';
    const index = requestUri.indexOf('/get/');
    const rawPath = index < 0 ? '' : requestUri.slice(index + '/get/'.length);
    if (rawPath === '') {
      throw new SystemError('结尾的 path 路径必须传递');
    }
    const path = decodeUrlPath(rawPath);
    const content = await this.files.readFile(configId, path);
    if (content === null) {
      logger.warn({ configId: configId.toString(), path }, '文件不存在');
      response.status(404).end();
      return;
    }
    const file = await this.files.getFileByConfigIdAndPath(configId, path);
    const filename = file?.name ? file.name : getName(path);
    response.status(200);
    for (const [name, value] of Object.entries(attachmentHeaders(filename, content))) {
      // Java 开启了 server.servlet.encoding.force，Tomcat 给所有类型补上字符集。用 setHeader 原样写出，不经 Express 的 res.set 改写
      response.setHeader(name, name === 'Content-Type' ? responseContentType(value) : value);
    }
    response.end(content);
  }

  /**
   * `/{configId}/get` 与 `/{configId}/get/` 同样匹配 Java 的 `/get/**`：配置编号照常绑定（不是数字时 400），路径为空，
   * Assert.notEmpty 抛出，按系统异常；免登录与租户规则同上。
   */
  @Route('GET', '/infra/file/:configId/get{/}', { permitAll: true, pathPermitAll: true, tenantIgnore: true })
  getFileContentWithoutPath(@Req() request: Request): Promise<void> {
    requiredLong(pathVariable('configId', request.params.configId as string | undefined), 'configId');
    return Promise.reject(new SystemError('结尾的 path 路径必须传递'));
  }

  /** FilePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'path', type: 'string', required: false })
  @ApiQuery({ name: 'type', type: 'string', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/file/page', requirePermission('infra:file:query'))
  async getFilePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<FileRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const path = query.string('path');
    const type = query.string('type');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    await ctx.authorize();
    const result = await this.files.getFilePage({ page, path, type, createTime });
    return success({ list: result.list.map(fileResp), total: result.total });
  }
}
