<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * 按内容和文件名识别文件类型，对应 Java 的 FileTypeUtils（底层是 Apache Tika 3.3.1 的 tika-core）。
 *
 * Tika 的 Java 侧只有 tika-core（没有 tika-parsers，也没有额外的 Detector 服务），`new Tika()` 的 DefaultDetector
 * 退化为 MimeTypes：先按 magic 字节和 XML 根元素识别，再把文件名当线索细分。本包移植了这条路径（Go 版 filetype 包的 PHP 移植），
 * 并内嵌 tika-core 里同一份 tika-mimetypes.xml（见 resources/NOTICE）。内部模型的命名与 Tika 一一对应：
 * MimeTypes、MimeType、MediaType、MediaTypeRegistry、Magic、MagicMatch、AndClause、OrClause、MinShouldMatchClause、
 * MagicDetector、Patterns、TextDetector、XmlRootExtractor、UriUtils（java.net.URI）。
 * 与 Java 的对照结果由 tests/fixtures/infra/file/filetype 下的用例表保证，用例由 Java 探针实跑生成。
 *
 * 已知局限（都只影响畸形输入，用例表里没有差异）：
 * - XML 根元素由手写的序言解析器提取（XmlScanner），近似 JDK 内置 Xerces 的致命错误与分块读取行为：
 *   UCS-4 与 EBCDIC 起始的文档一律视为取不到根元素；GBK、Big5、Shift_JIS、EUC 声明的文档只按「前导字节加尾字节为一个汉字」
 *   近似解码；XML 1.0 的名字字符表取自 JDK 的 XMLChar，XML 1.1 取第 5 版区间。
 * - 非法 UTF-8 的惰性解码阈值（前 4 个字符内的非法字节立即失败，其后推进到才失败）由探针标定，未还原 Xerces 的缓冲细节；
 *   Go 版的差分模糊测试对数十万条随机 XML 文档仍有 2 例不一致：根元素之后紧跟非法字节且文档带 DOCTYPE 内部实体，
 *   以及 XML 1.1 加内部实体引用。
 * - 序言解析器只记录内部子集里的实体以判断语法，不展开实体、不应用 ATTLIST 默认属性。
 * - Java 正则里的反向引用与环视（x-ms-owner、x-dbf 两条 magic）手写等价实现，`\b` 只支持出现在整条正则末尾
 *   （graphviz 的三条 magic）；换成新的 tika-mimetypes.xml 时需要重新核对（模型转储测试会报警）。
 * - 大小写转换、空白字符判定用 PHP（PCRE、mbstring）的 Unicode 表，与 Java 17 的 Unicode 版本不同时，仅在极少数新增字符上有差异。
 * - Java 的 MimeTypes.forName 会把未知类型登记进全局表，extension 不做这件事（不影响任何识别结果）。
 */
final class FileTypes
{
    /** 无法识别时的兜底类型，对应 MimeTypes.OCTET_STREAM。 */
    public const string OCTET_STREAM = 'application/octet-stream';

    /** 对应 FileTypeUtils.DETECT_LIMIT：通过流探测类型时最多读取的头部字节数。 */
    public const int DETECT_LIMIT = 256 * 1024;

    private function __construct() {}

    /**
     * 对应 FileTypeUtils#getMineType(byte[] data, String name)：先按内容识别，$name 非 null 时再把文件名当线索细分。
     * $name 为 null 等价于 Java 的 `tika.detect(data)`，否则是 `tika.detect(data, name)`；$name 不是纯文件名而是路径、
     * URL 或带 `#` `?` `%` 的字符串时，按 java.net.URI 的规则解析后取最后一段。
     * 只看 $data 的头部 64KB。无法识别返回 OCTET_STREAM；内部出错（模型载入失败、PCRE 回溯或 JIT 栈超限等，
     * Java 里捕获异常与 LinkageError 的分支）时抛出 \RuntimeException，调用方可以退回只按文件名识别，见 detectByName。
     *
     * @throws \RuntimeException
     */
    public static function detect(string $data, ?string $name): string
    {
        try {
            $resource = $name === null ? null : StringUtils::scrub($name);

            return MimeTypes::getDefault()->detect($data, $resource)->toString();
        } catch (\RuntimeException $e) {
            throw $e;
        } catch (\Throwable $e) {
            throw new \RuntimeException('filetype: 识别失败：' . $e->getMessage(), 0, $e);
        }
    }

    /**
     * 对应 FileTypeUtils#getMineType(String name) 与 detectByName：只按文件名（扩展名、整名、glob）识别。
     * 空白名字（hutool StrUtil.isBlank）返回 OCTET_STREAM；这里不做 URI 解析，名字原样参与匹配，先精确后小写。
     */
    public static function detectByName(?string $name): string
    {
        if ($name === null || StringUtils::isBlank($name)) {
            return self::OCTET_STREAM;
        }
        try {
            return MimeTypes::getDefault()->getMimeTypeByName(StringUtils::scrub($name))->name();
        } catch (\Throwable) {
            return self::OCTET_STREAM;
        }
    }

    /**
     * 对应 FileTypeUtils#detectReader / getMineType(InputStream, String)：从 $stream 当前位置读取最多 DETECT_LIMIT 字节
     * 用于识别。流的位置会前进，需要完整内容的调用方应事先记住位置并在识别后 rewind（或自己保存读到的头部）。
     * 与 Java 一致，读取失败直接抛出 \RuntimeException，不退回按文件名识别。
     *
     * @param resource $stream
     * @throws \RuntimeException
     */
    public static function detectStream($stream, ?string $name): string
    {
        $head = stream_get_contents($stream, self::DETECT_LIMIT);
        if ($head === false) {
            throw new \RuntimeException('filetype: 读取流失败');
        }

        return self::detect($head, $name);
    }

    /**
     * 对应 FileTypeUtils#getExtension：返回 $mimeType 登记的第一个扩展名（含点，如 ".pdf"）。
     * 类型未登记、没有扩展名或格式非法时返回空串（Java 在非法格式时记录警告并返回 null）。别名按规范类型查找，
     * 大小写不敏感，带参数的类型（`text/plain; charset=utf-8`）因为不在登记表里返回空串。
     */
    public static function extension(string $mimeType): string
    {
        // 登记的类型名都是 ASCII，含非法 UTF-8 的字符串不可能命中，也不会有扩展名
        if (!mb_check_encoding($mimeType, 'UTF-8')) {
            return '';
        }
        try {
            return MimeTypes::getDefault()->forName($mimeType)->getExtension();
        } catch (\RuntimeException) {
            return '';
        }
    }

    /**
     * 对应 FileTypeUtils#isImage：以 "image/" 开头（区分大小写）。
     */
    public static function isImage(?string $type): bool
    {
        return $type !== null && str_starts_with($type, 'image/');
    }

    /**
     * 对应 FileTypeUtils#isScriptable：同源直接打开时可能执行脚本的类型，
     * 包含 svg 或 html（忽略大小写），或以 xml 结尾（忽略大小写）。openxmlformats 的 document、sheet 等不属于此类。
     */
    public static function isScriptable(?string $type): bool
    {
        if ($type === null) {
            return false;
        }
        $lower = StringUtils::toLower($type);

        return str_contains($lower, 'svg') || str_contains($lower, 'html') || str_ends_with($lower, 'xml');
    }
}
