import 'reflect-metadata';

import type { Request } from 'express';
import { describe, expect, it, vi } from 'vitest';

import { initRequestState, type RequestState } from '../../framework/web/request-state.js';
import { WebContext } from '../../framework/web/web-context.js';
import { FileController } from './file.controller.js';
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

const mismatch = (source: string): string =>
  `请求参数不正确:Failed to convert property value of type '${source}' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file'; ` +
  `Cannot convert value of type '${source}' to required type 'org.springframework.web.multipart.MultipartFile' for property 'file': ` +
  'no matching editors or conversion strategy found';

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

  it.each([
    [[TEXT, FILE], 'v1'],
    [[FILE, TEXT], 'v0'],
  ])('同时有文本与文件时取文件，与先后无关：%j', async (parts, content) => {
    const { createFile, upload } = setup(parts, '?directory=d');
    expect(await upload()).toMatchObject({ code: 0, data: 'd/a.txt' });
    expect(createFile.mock.calls[0]?.[1].content.toString()).toBe(content);
  });
});
