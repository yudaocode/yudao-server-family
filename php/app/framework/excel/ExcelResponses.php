<?php

declare(strict_types=1);

namespace app\framework\excel;

use think\Response;

/**
 * Java ExcelUtils#write 的响应：没有 Content-Type 与 Content-Disposition。Java 在 Fesod 写出并刷新响应之后才设置这两个头，
 * 响应已提交，设置不生效。整个文件在内存里生成后一次写出；生成失败时抛出异常，由统一的异常处理转成 JSON 错误响应。
 */
final class ExcelResponses
{
    /**
     * filename 对应 Java 同名参数，不写进响应。
     */
    public static function write(string $filename, Sheet $sheet): Response
    {
        // 空的 Content-Type 用来去掉 PHP 默认的 text/html，nginx 不会发出空值
        return Response::create($sheet->xlsx(), 'html', 200)->header(['Content-Type' => '']);
    }
}
