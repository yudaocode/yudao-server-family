/**
 * multipart/form-data 请求体按 Servlet 参数与 Spring MultipartFile 解析（同 Go framework/web/multipart.go）。
 *
 * 不用 Multer：busboy 只给出它自己解析出的文件名，做不到 Tomcat FileUploadBase 与 Spring ContentDisposition 的取名
 * 规则（`filename*` 优先、编码字、裸参数让请求失败等），见 nodejs/AGENTS.md 第 9 节。请求体已由 rawBodyMiddleware
 * 读入内存（上限 32 MiB），这里在内存里按部件切分，不写临时文件。
 *
 * 上限取固定 Java 的实际配置：spring.servlet.multipart（整个请求 32 MiB、每个部分 16 MiB），Tomcat 10.1.55 Connector
 * 默认的 maxPartCount 50、maxPartHeaderSize 512、maxPostSize 2 MiB（只算文本字段）。
 */
import type { Request } from 'express';

import { exception0, GlobalErrorCodes, SystemError, typeMismatch } from '../../common/exception/service-exception.js';
import { formDataPart, javaUtf8, springDispositionValid, springFilename } from './content-disposition.js';
import { type RawBody, requestState } from '../request-state.js';

/** 整个请求的上限，与全局请求体上限（http-middleware 的 MAX_REQUEST_BODY_BYTES）相同。 */
export const MULTIPART_MAX_REQUEST_BYTES = 32 * 1024 * 1024;
export const MULTIPART_MAX_ITEM_BYTES = 16 * 1024 * 1024;
export const MULTIPART_MAX_PARTS = 50;
export const MULTIPART_MAX_HEADER_BYTES = 512;
export const MULTIPART_MAX_POST_SIZE = 2 * 1024 * 1024;

/** 解析失败的固定分类（不带请求头或正文的原文，不往外传、不进日志）。 */
export type MultipartError = 'limit' | 'boundary' | 'malformed' | 'disposition';

const ERROR_MESSAGES: Record<MultipartError, string> = {
  limit: 'multipart 请求超出限制',
  boundary: 'multipart 请求缺少合法的 boundary',
  malformed: 'multipart 请求体格式错误',
  disposition: 'multipart 部件的 Content-Disposition 无法按 Spring ContentDisposition 解析',
};

/** multipart 请求里带 filename 的部分（Tomcat 认定的文件部件）。filename 为 null 时 Spring 把它当参数，不是 MultipartFile。 */
export interface MultipartFilePart {
  readonly field: string;
  readonly filename: string | null;
  readonly content: Buffer;
}

/** 一次请求解析出的 multipart 内容：解析失败时 error 非空、没有参数与文件。 */
export interface MultipartForm {
  /** 文本字段，按出现顺序（同名多值依次排列）。 */
  readonly params: ReadonlyArray<readonly [string, string]>;
  readonly files: readonly MultipartFilePart[];
  readonly error: MultipartError | null;
}

/** Spring MultipartFile：原文件名（getOriginalFilename）与内容。 */
export interface UploadedFile {
  readonly filename: string;
  readonly size: number;
  readonly content: Buffer;
}

const FAILED = (error: MultipartError): MultipartForm => ({ params: [], files: [], error });

/** Content-Type 以 `multipart/form-data` 开头（不区分大小写，同 Spring StandardServletMultipartResolver#isMultipart）。 */
export function isMultipartFormData(contentType: string | undefined): boolean {
  return (contentType ?? '').toLowerCase().startsWith('multipart/form-data');
}

/**
 * 本次请求的 multipart 内容（只解析一次）；不是 multipart/form-data 时为 null。其它 multipart 类型（如顶层
 * multipart/mixed）不解析（同 Go，nodejs/AGENTS.md 第 13 节）。
 */
export function multipartFormOf(request: Request): MultipartForm | null {
  const state = requestState(request);
  if (state.multipart !== undefined) {
    return state.multipart;
  }
  const contentType = request.headers['content-type'];
  const form = isMultipartFormData(contentType)
    ? parseMultipart(contentType ?? '', state.body, declaredLength(request.headers['content-length']))
    : null;
  state.multipart = form;
  return form;
}

function declaredLength(value: string | undefined): number | null {
  return value !== undefined && /^\d+$/.test(value) ? Number(value) : null;
}

/** StandardMultipartHttpServletRequest#getFiles：名为 field、Spring 取得到文件名的文件部件；解析失败时为空。 */
function fileParts(request: Request, field: string): MultipartFilePart[] {
  const form = multipartFormOf(request);
  return form === null || form.error !== null ? [] : form.files.filter((item) => item.field === field && item.filename !== null);
}

/** StandardMultipartHttpServletRequest#getFile：第一个同名文件部件；没有或解析失败时为 null。 */
export function formFile(request: Request, field: string): UploadedFile | null {
  const file = fileParts(request, field)[0];
  return file === undefined ? null : { filename: file.filename!, size: file.content.length, content: file.content };
}

export const MULTIPART_FILE_TYPE = 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile';

/** 参数传成文件时 Spring 绑定的来源类型：一个是文件，多个是列表；没有同名文件时为 null。同名的文本参数不影响结果。 */
export function fileParamType(request: Request, field: string): string | null {
  const count = fileParts(request, field).length;
  return count === 0 ? null : count === 1 ? MULTIPART_FILE_TYPE : 'java.util.ArrayList';
}

/** `@RequestParam Boolean` 传成文件时的类型转换错误；没有同名文件时为 null。 */
export function fileAsBooleanError(request: Request, name: string): Error | null {
  const source = fileParamType(request, name);
  if (source === null) {
    return null;
  }
  const types = `value of type '${source}' to required type 'java.lang.Boolean'`;
  const cause =
    source === MULTIPART_FILE_TYPE
      ? `Cannot convert ${types} for property '${name}': PropertyEditor [org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '${source}'`
      : `Failed to convert from type [${source}<?>] to type [@org.springframework.web.bind.annotation.RequestParam java.lang.Boolean] for value [[...]]`;
  return typeMismatch(`Method parameter '${name}': Failed to convert ${types}; ${cause}`);
}

/**
 * DispatcherServlet#checkMultipart：解析失败时在查找处理器之前报错（过滤器阶段的 401、租户守卫照常在前）。超限类错误
 * 400「上传文件过大，请调整后重试」（MaxUploadSizeExceededException），其它格式错误按系统异常。
 */
export function multipartFailure(request: Request): Error | null {
  const form = multipartFormOf(request);
  if (form === null || form.error === null) {
    return null;
  }
  if (form.error === 'limit') {
    return exception0(GlobalErrorCodes.BAD_REQUEST.code, '上传文件过大，请调整后重试');
  }
  return new SystemError(ERROR_MESSAGES[form.error]);
}

/**
 * 解析 multipart 请求体。FileItemIteratorImpl#init：声明的长度超过整包上限时不解析，直接失败；之后才取 boundary，
 * Content-Type 参数不合法同样按缺 boundary 处理。
 */
export function parseMultipart(contentType: string, body: RawBody | null, contentLength: number | null): MultipartForm {
  if ((contentLength !== null && contentLength > MULTIPART_MAX_REQUEST_BYTES) || body?.overflow === true) {
    return FAILED('limit');
  }
  const boundary = mediaTypeParams(contentType)?.get('boundary');
  if (boundary === undefined || boundary === '') {
    return FAILED('boundary');
  }
  try {
    return readParts(body?.bytes ?? Buffer.alloc(0), boundary);
  } catch (error) {
    if (error instanceof MultipartParseError) {
      return FAILED(error.kind);
    }
    throw error;
  }
}

class MultipartParseError extends Error {
  constructor(readonly kind: MultipartError) {
    super(ERROR_MESSAGES[kind]);
  }
}

const TSPECIALS = '()<>@,;:\\"/[]?=';

function isTokenChar(c: string): boolean {
  const code = c.charCodeAt(0);
  return code > 0x20 && code < 0x7f && !TSPECIALS.includes(c);
}

/**
 * 媒体类型的参数（同 Go mime.ParseMediaType 的判定）：`; 名=值`，值是 token 或引号串（`\` 转义）；参数名转小写，
 * 同名参数、空参数（`;;`）、缺 `=` 时不合法（null）；结尾单个 `;` 忽略。
 */
function mediaTypeParams(contentType: string): Map<string, string> | null {
  const semicolon = contentType.indexOf(';');
  const mediaType = (semicolon < 0 ? contentType : contentType.slice(0, semicolon)).trim();
  if (!/^[^\s()<>@,;:\\"/[\]?=]+\/[^\s()<>@,;:\\"/[\]?=]+$/.test(mediaType)) {
    return null;
  }
  const params = new Map<string, string>();
  let rest = semicolon < 0 ? '' : contentType.slice(semicolon);
  for (;;) {
    rest = rest.replace(/^\s+/, '');
    if (!rest.startsWith(';')) {
      break;
    }
    rest = rest.slice(1).replace(/^\s+/, '');
    if (rest === '') {
      break; // 结尾的 `;`
    }
    let i = 0;
    while (i < rest.length && isTokenChar(rest[i]!)) {
      i++;
    }
    const name = rest.slice(0, i).toLowerCase();
    rest = rest.slice(i).replace(/^\s+/, '');
    if (name === '' || !rest.startsWith('=')) {
      return null;
    }
    rest = rest.slice(1).replace(/^\s+/, '');
    let value: string;
    if (rest.startsWith('"')) {
      let j = 1;
      value = '';
      for (; j < rest.length && rest[j] !== '"'; j++) {
        if (rest[j] === '\\' && j + 1 < rest.length) {
          j++;
        }
        value += rest[j];
      }
      if (j >= rest.length) {
        return null;
      }
      rest = rest.slice(j + 1);
    } else {
      let j = 0;
      while (j < rest.length && isTokenChar(rest[j]!)) {
        j++;
      }
      if (j === 0) {
        return null;
      }
      value = rest.slice(0, j);
      rest = rest.slice(j);
    }
    if (params.has(name)) {
      return null;
    }
    params.set(name, value);
  }
  return rest.trim() === '' ? params : null;
}

const CR = 0x0d;
const LF = 0x0a;
const DASH = 0x2d;

function isLwsp(byte: number | undefined): boolean {
  return byte === 0x20 || byte === 0x09;
}

/**
 * 逐个读取部件（同 Go mime/multipart 的分隔规则）：跳过第一个分隔行之前的前言；分隔行是 `--boundary` 加可选的空白与
 * 换行（CRLF 或 LF），`--boundary--` 结束；部件内容到下一个分隔行之前的换行为止，`--boundary` 之后不是 `-`、空白或换行
 * 时不算分隔。没有结尾分隔就到了正文末尾按格式错误。
 *
 * 只有合法的顶层表单部件（formDataPart）是参数或文件，其余部件跳过、不计部件数（Tomcat FileItemIteratorImpl#findNextItem）；
 * 部件头的大小上限对所有部件生效。带 name、Content-Type 为 multipart/mixed 的部件整个跳过。Spring 在 Tomcat 读完全部
 * 部件后才检查 Content-Disposition，所以记下第一个不合法的部件、读到结尾再报（超限先于它）。
 */
function readParts(body: Buffer, boundary: string): MultipartForm {
  const dash = Buffer.from(`--${boundary}`, 'utf8');
  let pos = findFirstDelimiter(body, dash);
  const params: Array<[string, string]> = [];
  const files: MultipartFilePart[] = [];
  let postSize = 0;
  let count = 0;
  let dispositionInvalid = false;
  for (;;) {
    // pos 指向分隔行 `--boundary` 之后
    if (body[pos] === DASH && body[pos + 1] === DASH) {
      break; // 结尾分隔
    }
    pos = skipLineEnd(body, pos);
    const { headers, bodyStart } = readHeaders(body, pos);
    const { contentEnd, next } = findNextDelimiter(body, bodyStart, dash);
    pos = next;
    const disposition = headerValue(headers, 'content-disposition');
    const part = formDataPart(disposition);
    if (part === null || headerValue(headers, 'content-type').toLowerCase().startsWith('multipart/mixed')) {
      continue;
    }
    if (!dispositionInvalid && !springDispositionValid(disposition)) {
      dispositionInvalid = true;
    }
    if (count >= MULTIPART_MAX_PARTS) {
      throw new MultipartParseError('limit');
    }
    count++;
    const content = body.subarray(bodyStart, contentEnd);
    if (content.length > MULTIPART_MAX_ITEM_BYTES) {
      throw new MultipartParseError('limit');
    }
    if (part.isFile) {
      files.push({ field: part.name, filename: springFilename(disposition), content });
      continue;
    }
    postSize += Buffer.byteLength(part.name, 'utf8') + 1 + content.length + 1;
    if (postSize > MULTIPART_MAX_POST_SIZE) {
      throw new MultipartParseError('limit');
    }
    params.push([part.name, javaUtf8(content)]);
  }
  if (dispositionInvalid) {
    throw new MultipartParseError('disposition');
  }
  return { params, files, error: null };
}

/** 第一个分隔行（行首的 `--boundary`，其后是 `-`、空白或换行）之后的位置。 */
function findFirstDelimiter(body: Buffer, dash: Buffer): number {
  let from = 0;
  for (;;) {
    const index = body.indexOf(dash, from);
    if (index < 0) {
      throw new MultipartParseError('malformed');
    }
    const lineStart = index === 0 || body[index - 1] === LF;
    if (lineStart && isDelimiterTail(body, index + dash.length)) {
      return index + dash.length;
    }
    from = index + 1;
  }
}

/** `--boundary` 之后：`--`（结尾），或可选空白加换行。 */
function isDelimiterTail(body: Buffer, at: number): boolean {
  if (body[at] === DASH && body[at + 1] === DASH) {
    return true;
  }
  let i = at;
  while (isLwsp(body[i])) {
    i++;
  }
  return body[i] === LF || (body[i] === CR && body[i + 1] === LF);
}

function skipLineEnd(body: Buffer, at: number): number {
  let i = at;
  while (isLwsp(body[i])) {
    i++;
  }
  if (body[i] === CR && body[i + 1] === LF) {
    return i + 2;
  }
  if (body[i] === LF) {
    return i + 1;
  }
  throw new MultipartParseError('malformed');
}

/** 部件内容之后的下一个分隔行：内容到分隔行之前的换行（CRLF 或 LF）为止；返回内容结尾与分隔行 `--boundary` 之后的位置。 */
function findNextDelimiter(body: Buffer, from: number, dash: Buffer): { contentEnd: number; next: number } {
  let search = from;
  for (;;) {
    const index = body.indexOf(dash, search);
    if (index < 0) {
      throw new MultipartParseError('malformed');
    }
    if (index > from && body[index - 1] === LF && isDelimiterTail(body, index + dash.length)) {
      const contentEnd = index >= from + 2 && body[index - 2] === CR ? index - 2 : index - 1;
      return { contentEnd, next: index + dash.length };
    }
    if (index === from && from > 0 && body[from - 1] === LF && isDelimiterTail(body, index + dash.length)) {
      // 空内容：头部结束的空行之后紧跟分隔行（换行由空行提供）
      return { contentEnd: from, next: index + dash.length };
    }
    search = index + 1;
  }
}

type PartHeaders = Array<[string, string]>;

/**
 * textproto 式的部件头：`名称: 值`，以空白开头的续行接到上一行；没有冒号或名称不合法时按格式错误。
 * 大小同 Tomcat MultipartStream#readHeaders，从分隔行的下一行起按原始字节计，含结尾的空行，边读边判超限。
 */
function readHeaders(body: Buffer, from: number): { headers: PartHeaders; bodyStart: number } {
  const headers: PartHeaders = [];
  let pos = from;
  for (;;) {
    const lineEnd = body.indexOf(LF, pos);
    if ((lineEnd < 0 ? body.length : lineEnd + 1) - from > MULTIPART_MAX_HEADER_BYTES) {
      throw new MultipartParseError('limit');
    }
    if (lineEnd < 0) {
      throw new MultipartParseError('malformed');
    }
    const line = body.subarray(pos, lineEnd > pos && body[lineEnd - 1] === CR ? lineEnd - 1 : lineEnd);
    pos = lineEnd + 1;
    if (line.length === 0) {
      return { headers, bodyStart: pos };
    }
    if (isLwsp(line[0])) {
      const last = headers.at(-1);
      if (last === undefined) {
        throw new MultipartParseError('malformed');
      }
      last[1] = `${last[1]} ${javaUtf8(line).trim()}`;
      continue;
    }
    const colon = line.indexOf(0x3a);
    if (colon <= 0) {
      throw new MultipartParseError('malformed');
    }
    const name = line.subarray(0, colon).toString('latin1');
    if (!/^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/.test(name)) {
      throw new MultipartParseError('malformed');
    }
    headers.push([name, javaUtf8(line.subarray(colon + 1)).replace(/^[ \t]+|[ \t]+$/g, '')]);
  }
}

function headerValue(headers: PartHeaders, name: string): string {
  return headers.find(([key]) => key.toLowerCase() === name)?.[1] ?? '';
}
