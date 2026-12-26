import 'reflect-metadata';

import type { Request, Response } from 'express';
import { describe, expect, it, vi } from 'vitest';

import { initRequestState, type RequestState } from '../../framework/web/request-state.js';
import { WebContext } from '../../framework/web/web-context.js';
import { FileController, responseContentType } from './file.controller.js';
import type { FileService } from './file.service.js';

const TEXT = 'Content-Disposition: form-data; name="file"';
const FILE = 'Content-Disposition: form-data; name="file"; filename="a.txt"';

function setup(parts: string[], query = '') {
  const body = `${parts.map((headers, i) => `--b\r\n${headers}\r\n\r\nv${i}\r\n`).join('')}--b--\r\n`;
  const request = {
    method: 'POST',
    originalUrl: `/admin-api/infra/file/upload${query}`,
    headers: { 'content-type': 'multipart/form-data; boundary=b' },
  } as unknown as Request;
  initRequestState(request, { body: { bytes: Buffer.from(body), overflow: false }, formParams: null } as unknown as RequestState);
  const ctx = new WebContext(request);
  vi.spyOn(ctx, 'client').mockReturnValue({ operator: 1n } as ReturnType<WebContext['client']>);
  const createFile = vi.fn(async (_operator: bigint | null, file: { name: string; content: Buffer }, directory: string) => `${directory}/${file.name}`);
  const controller = new FileController({ createFile } as unknown as FileService);
  return { createFile, upload: () => controller.uploadFile(ctx, request) };
}

const DIRECTORY = 'Content-Disposition: form-data; name="directory"';
const DIRECTORY_FILE = `${DIRECTORY}; filename="d.txt"`;

const mismatch = (source: string): string =>
  `请求参数不正确:Failed to convert property value of type '${source}' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file'; ` +
  `Cannot convert value of type '${source}' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file': ` +
  'no matching editors or conversion strategy found';

const FILE_TYPE = 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile';
const DIRECTORY_MISMATCH =
  `请求参数不正确:Failed to convert property value of type '${FILE_TYPE}' to required type 'java.lang.String' for property 'directory'; ` +
  `Cannot convert value of type '${FILE_TYPE}' to required type 'java.lang.String' for property 'directory': no matching editors or conversion strategy found`;
const DIRECTORY_LIST_MISMATCH =
  "请求参数不正确:Failed to convert property value of type 'java.util.ArrayList' to required type 'java.lang.String' for property 'directory'; " +
  'Failed to convert from type [java.util.ArrayList<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]';

// 文案取自固定 Java 9be291b8 实跑（e2e/tests/test_infra_file.py 的 test_file_sent_as_text；多个文本同 rust/infra/src/file/handler.rs）
describe('上传文件的 file 参数', () => {
  it.each([
    ['一个文本部件', [TEXT], '', mismatch('java.lang.String')],
    ['两个文本部件', [TEXT, TEXT], '', mismatch('java.lang.String[]')],
    ['查询串里的文本，先于目录校验', [], '?file=x&directory=../x', mismatch('java.lang.String')],
    ['没有 file', ['Content-Disposition: form-data; name=other'], '', '请求参数不正确:文件附件不能为空'],
  ])('%s', async (_name, parts, query, message) => {
    const { createFile, upload } = setup(parts, query);
    await expect(upload()).rejects.toMatchObject({ code: 400, message });
    expect(createFile).not.toHaveBeenCalled();
  });

  // 文案与先后取自 Spring 6.2.19 ExtendedServletRequestDataBinder 实跑
  it.each([
    ['一个文件', [FILE, DIRECTORY_FILE], DIRECTORY_MISMATCH],
    ['两个文件', [FILE, DIRECTORY_FILE, DIRECTORY_FILE], DIRECTORY_LIST_MISMATCH],
    ['同名文本不影响', [FILE, DIRECTORY, DIRECTORY_FILE], DIRECTORY_MISMATCH],
    ['先于缺 file', [DIRECTORY_FILE], DIRECTORY_MISMATCH],
    ['file 是文本时先报 file', [DIRECTORY_FILE, TEXT], mismatch('java.lang.String')],
    ['file 是文本、directory 另有文本时先报 directory', [TEXT, DIRECTORY, DIRECTORY_FILE], DIRECTORY_MISMATCH],
  ])('directory 传成文件：%s', async (_name, parts, message) => {
    const { createFile, upload } = setup(parts);
    await expect(upload()).rejects.toMatchObject({ code: 400, message });
    expect(createFile).not.toHaveBeenCalled();
  });

  it.each([
    [[TEXT, FILE], 'v1'],
    [[FILE, TEXT], 'v0'],
  ])('同时有文本与文件时取文件，与先后无关：%j', async (parts, content) => {
    const { createFile, upload } = setup(parts, '?directory=d');
    expect(await upload()).toMatchObject({ code: 0, data: 'd/a.txt' });
    expect(createFile.mock.calls[0]?.[1].content.toString()).toBe(content);
  });
});

it('下载的 Content-Type 带字符集，图片也一样', async () => {
  const service = {
    readFile: async (_configId: bigint, path: string) => (path.endsWith('.png') ? Buffer.from('89504e470d0a1a0a', 'hex') : Buffer.from('hello')),
    getFileByConfigIdAndPath: async () => null,
  };
  const controller = new FileController(service as unknown as FileService);
  const contentType = async (name: string): Promise<unknown> => {
    const headers = new Map<string, unknown>();
    const response = { status: () => response, setHeader: (key: string, value: unknown) => headers.set(key, value), end: () => undefined };
    const request = { params: { configId: '4' }, originalUrl: `/admin-api/infra/file/4/get/${name}` };
    await controller.getFileContent(request as unknown as Request, response as unknown as Response);
    return headers.get('Content-Type');
  };
  expect(await contentType('a.png')).toBe('image/png;charset=UTF-8');
  expect(await contentType('a.txt')).toBe('text/plain;charset=UTF-8');
  expect(responseContentType('image/png')).toBe('image/png;charset=UTF-8');
  expect(responseContentType('image/x-os2-graphics; charset=binary')).toBe('image/x-os2-graphics; charset=binary');
});
