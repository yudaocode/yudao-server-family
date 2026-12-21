/**
 * 导出下载的写出：状态 200，头逐个 `setHeader` 原样写出（Express 的 `res.set` 会给 text 类型的 Content-Type 补 charset），
 * 再写内容（同 codegen 下载）。
 */
import type { Response } from 'express';

import type { ExcelDownload } from './excel-writer.js';

export function sendExcel(response: Response, download: ExcelDownload): void {
  response.status(200);
  for (const [name, value] of Object.entries(download.headers)) {
    response.setHeader(name, value);
  }
  response.end(download.body);
}
