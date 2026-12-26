/** 导出下载的写出：Java 实际响应没有两个文件响应头，只写状态和文件内容。 */
import type { Response } from 'express';

import type { ExcelDownload } from './excel-writer.js';

export function sendExcel(response: Response, download: ExcelDownload): void {
  response.status(200);
  response.end(download.body);
}
