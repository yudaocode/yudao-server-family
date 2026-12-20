<?php

declare(strict_types=1);

namespace app\framework\excel;

use think\Response;

/**
 * Java ExcelUtils#write 的响应：`Content-Disposition: attachment;filename=<URLEncoder 编码>`、
 * `Content-Type: application/vnd.ms-excel;charset=UTF-8`。整个文件在内存里生成后一次写出；生成失败时抛出异常，
 * 由统一的异常处理转成 JSON 错误响应（Java 在写完之后才设置响应头，失败时同样是 JSON）。
 */
final class ExcelResponses
{
    public const string CONTENT_TYPE = 'application/vnd.ms-excel;charset=UTF-8';

    public static function write(string $filename, Sheet $sheet): Response
    {
        $content = $sheet->xlsx();

        return Response::create($content, 'html', 200)->header([
            'Content-Disposition' => 'attachment;filename=' . self::urlEncode($filename),
            'Content-Type' => self::CONTENT_TYPE,
        ]);
    }

    /**
     * java.net.URLEncoder.encode(text, UTF-8)：字母数字与 `.-*_` 原样，空格为 `+`，其余按 UTF-8 字节写成大写的 %XX。
     */
    public static function urlEncode(string $text): string
    {
        $encoded = rawurlencode(mb_scrub($text, 'UTF-8'));

        // rawurlencode 保留 `-._~`、空格为 %20；Java 保留 `-._*`，`~` 编码为 %7E，空格为 `+`
        return strtr($encoded, ['%20' => '+', '%2A' => '*', '~' => '%7E']);
    }
}
