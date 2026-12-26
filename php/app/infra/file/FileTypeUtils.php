<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\apilog\StringUtils;
use app\framework\web\HttpUtils;
use app\infra\file\filetype\FileTypes;
use think\Response;

/**
 * Java FileTypeUtils：按内容与文件名识别类型（filetype 包移植的 Tika 识别），以及下载的附件响应。
 */
final class FileTypeUtils
{
    /**
     * FileTypeUtils#getMineType(byte[], String) 与 #detectContent：只看头部 DETECT_LIMIT 字节；内部出错（Java 捕获异常与
     * LinkageError 的分支）时退回只按文件名识别。name 为 null 时只按内容识别。
     */
    public static function getMineType(string $data, ?string $name): string
    {
        try {
            return FileTypes::detect(substr($data, 0, FileTypes::DETECT_LIMIT), $name);
        } catch (\RuntimeException) {
            return FileTypes::detectByName($name);
        }
    }

    /**
     * FileTypeUtils#writeAttachment(HttpServletResponse, String, InputStream)：类型按头部内容与文件名识别，内容本身是
     * SVG、HTML、XML 等可携带脚本的类型时以内容为准；普通图片 inline，其它 attachment，可携带脚本的类型另加
     * `Content-Security-Policy: sandbox`。与 Java 的流式输出一样不设 Content-Length、Accept-Ranges，不支持 Range。
     * 类型后面都带 `;charset=UTF-8`：Java 开启了 `server.servlet.encoding.force`，Tomcat 给 Content-Type 补上字符集；
     * 类型自带 charset 参数时（`image/x-os2-graphics; charset=binary`）用它自己的，分号后的空格去掉。
     */
    public static function attachment(string $filename, string $content): Response
    {
        $mimeType = self::getMineType($content, $filename);
        $contentType = self::getMineType($content, null);
        if (!FileTypes::isScriptable($mimeType) && FileTypes::isScriptable($contentType)) {
            $mimeType = $contentType;
        }
        $header = str_contains($mimeType, '; charset=') ? str_replace('; charset=', ';charset=', $mimeType) : $mimeType . ';charset=UTF-8';
        $headers = ['Content-Type' => $header, 'X-Content-Type-Options' => 'nosniff'];
        if (FileTypes::isImage($mimeType) && !FileTypes::isScriptable($mimeType)) {
            $headers['Content-Disposition'] = self::contentDisposition('inline', $filename);
        } else {
            $headers['Content-Disposition'] = self::contentDisposition('attachment', $filename);
            if (FileTypes::isScriptable($mimeType)) {
                $headers['Content-Security-Policy'] = 'sandbox';
            }
        }

        return Response::create($content, 'html', 200)->header($headers);
    }

    /**
     * FileTypeUtils#buildContentDisposition：`类型;filename="退化文件名";filename*=UTF-8''编码文件名`（分号后没有空格）。
     */
    public static function contentDisposition(string $type, string $filename): string
    {
        return $type . ';filename="' . self::fallbackFilename($filename) . "\";filename*=UTF-8''" . HttpUtils::encodePathSegment($filename);
    }

    /**
     * FileTypeUtils#buildFallbackFilename：空时为 download；逐个 UTF-16 字符处理，`"` 与 `\` 前加 `\`，可打印 ASCII
     * 原样，其余换成 `_`（增补平面字符是两个 `_`）。
     */
    public static function fallbackFilename(string $filename): string
    {
        if ($filename === '') {
            return 'download';
        }
        $out = '';
        foreach (mb_str_split(StringUtils::scrub($filename), 1, 'UTF-8') as $char) {
            $code = mb_ord($char, 'UTF-8');
            $out .= match (true) {
                $char === '"', $char === '\\' => '\\' . $char,
                $code >= 0x20 && $code <= 0x7E => $char,
                $code > 0xFFFF => '__',
                default => '_',
            };
        }

        return $out;
    }
}
