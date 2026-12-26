<?php

declare(strict_types=1);

namespace app\framework\web\binding;

use app\framework\common\exception\ServiceException;

/**
 * multipart/form-data 请求体按 Servlet 参数解析（同 Go `web/multipart.go`，go/AGENTS.md 第 4 节）：
 * - Content-Type 以 `multipart/form-data` 开头（不区分大小写）就按 multipart 处理，对任何 HTTP 方法都解析；参数按 Go
 *   mime.ParseMediaType 严格解析，缺 boundary、boundary 为空或参数不合法时失败，不当普通请求；
 * - 上限取固定 Java 的实际配置：整个请求 32 MiB（声明的 Content-Length 超过时不读正文）、每个部分 16 MiB
 *   （spring.servlet.multipart），表单部件数 50、部件头 512 字节（含结尾空行）、文本字段合计 2 MiB（Tomcat Connector 默认）；
 * - 只有合法的顶层表单部件（MultipartDisposition::formDataPart）是参数或文件，其余部件（没有 Content-Disposition、
 *   attachment、没有 name、带 name 的 multipart/mixed）跳过、不计部件数；没有 filename 的是参数，带 filename 的
 *   （包括没有值和空值）是文件；
 * - Tomcat 读完全部部件后，Spring 再按 ContentDisposition#parse 检查每个表单部件，失败时整个请求失败（超限先报）。
 *
 * 失败时没有请求体参数（Java 在文本字段合计超限时保留已经加入的字段，PHP 同 Go 不复刻），由 failure() 在过滤器之后、
 * 查找处理器之前报错（DispatcherServlet#checkMultipart）：超限 400「上传文件过大，请调整后重试」，其它按系统异常，
 * 错误只用固定分类，不带请求头或正文原文。部件内容留在内存里（整个请求不超过 32 MiB），请求结束即释放。
 *
 * 与 Go 的差异：Content-Type 带 RFC 2231 写法的 `boundary*=` 时 Go 会解码取用，这里不认（按缺 boundary 失败）；
 * Go 的行缓冲区限制（前导文本单行超过 4 KiB 失败）不复刻。
 */
final class MultipartForm
{
    public const int MAX_REQUEST_BYTES = 32 * 1024 * 1024;
    public const int MAX_ITEM_BYTES = 16 * 1024 * 1024;
    public const int MAX_PARTS = 50;
    public const int MAX_HEADER_BYTES = 512;
    public const int MAX_POST_SIZE = 2 * 1024 * 1024;

    public const string ERROR_LIMIT = 'multipart 请求超出限制';
    public const string ERROR_BOUNDARY = 'multipart 请求缺少合法的 boundary';
    public const string ERROR_MALFORMED = 'multipart 请求体格式错误';
    public const string ERROR_DISPOSITION = 'multipart 部件的 Content-Disposition 无法按 Spring ContentDisposition 解析';

    private const string TSPECIALS = '()<>@,;:\\"/[]?=';

    /**
     * @param array<string, list<string>> $values 参数名（首次出现的顺序）→ 取值
     * @param list<array{field: string, filename: ?string, content: string}> $files
     */
    private function __construct(
        public readonly array $values,
        private readonly array $files,
        public readonly ?string $error,
    ) {}

    /**
     * Spring StandardServletMultipartResolver#isMultipart 的判断（按前缀，不区分大小写）。
     */
    public static function isMultipart(string $contentType): bool
    {
        return strncasecmp($contentType, 'multipart/form-data', 19) === 0;
    }

    /**
     * @param \Closure(): string $readBody 读取请求体（最多 MAX_REQUEST_BYTES + 1 字节）
     */
    public static function parse(string $contentType, ?int $declaredLength, \Closure $readBody): self
    {
        if ($declaredLength !== null && $declaredLength > self::MAX_REQUEST_BYTES) {
            return self::failed(self::ERROR_LIMIT);
        }
        $boundary = self::boundary($contentType);
        if ($boundary === null || $boundary === '') {
            return self::failed(self::ERROR_BOUNDARY);
        }
        $body = $readBody();
        if (strlen($body) > self::MAX_REQUEST_BYTES) {
            return self::failed(self::ERROR_LIMIT);
        }
        try {
            return (new MultipartReader($body, $boundary))->read();
        } catch (MultipartError $e) {
            return self::failed($e->getMessage());
        }
    }

    /**
     * @param array<string, list<string>> $values
     * @param list<array{field: string, filename: ?string, content: string}> $files
     */
    public static function of(array $values, array $files): self
    {
        return new self($values, $files, null);
    }

    private static function failed(string $error): self
    {
        return new self([], [], $error);
    }

    public function params(): Params
    {
        return new Params($this->error === null ? $this->values : []);
    }

    /**
     * StandardMultipartHttpServletRequest#getFile：名为 field 的第一个文件部件（只含 Spring 取得到文件名的部件）；
     * 解析失败或没有时为 null。多个同名文件部件时 Java 数据绑定按多文件处理，这里取第一个（同 Go）。
     */
    public function file(string $field): ?UploadedFile
    {
        if ($this->error !== null) {
            return null;
        }
        foreach ($this->files as $file) {
            if ($file['field'] === $field && $file['filename'] !== null) {
                return new UploadedFile($file['filename'], $file['content']);
            }
        }

        return null;
    }

    /**
     * StandardMultipartHttpServletRequest#getFiles 的个数：名为 field、Spring 取得到文件名的文件部件。
     */
    public function countFiles(string $field): int
    {
        return $this->error !== null ? 0 : count(array_filter(
            $this->files,
            static fn(array $file): bool => $file['field'] === $field && $file['filename'] !== null,
        ));
    }

    /**
     * DispatcherServlet#checkMultipart：解析失败时抛出（超限是 400 业务异常，其它是系统异常），成功时什么都不做。
     */
    public function failure(): ?\Throwable
    {
        return match ($this->error) {
            null => null,
            self::ERROR_LIMIT => ServiceException::raw(400, '上传文件过大，请调整后重试'),
            default => new \RuntimeException($this->error),
        };
    }

    /**
     * Go mime.ParseMediaType 取 boundary：媒体类型须是 `token` 或 `token/token`；参数逐个按 `; 名=值` 解析（值是
     * token 或带引号的字符串），格式不对或同名参数取值不同时失败（返回 null），结尾多余的分号忽略。带 `*` 的参数名
     * （RFC 2231）不参与。
     */
    public static function boundary(string $contentType): ?string
    {
        $index = strpos($contentType, ';');
        $base = $index === false ? $contentType : substr($contentType, 0, $index);
        if (!self::validMediaType(strtolower(trim($base)))) {
            return null;
        }
        $rest = substr($contentType, strlen($base));
        $params = [];
        while ($rest !== '') {
            $rest = ltrim($rest, " \t\n\x0B\f\r");
            if ($rest === '') {
                break;
            }
            [$key, $value, $next] = self::consumeMediaParam($rest);
            if ($key === '') {
                if (trim($next) === ';') {
                    break;
                }

                return null;
            }
            if (!str_contains($key, '*')) {
                if (array_key_exists($key, $params) && $params[$key] !== $value) {
                    return null;
                }
                $params[$key] = $value;
            }
            $rest = $next;
        }

        return $params['boundary'] ?? null;
    }

    private static function validMediaType(string $type): bool
    {
        [$main, $rest] = self::consumeToken($type);
        if ($main === '') {
            return false;
        }
        if ($rest === '') {
            return true;
        }
        if (!str_starts_with($rest, '/')) {
            return false;
        }
        [$sub, $rest] = self::consumeToken(substr($rest, 1));

        return $sub !== '' && $rest === '';
    }

    /**
     * @return array{0: string, 1: string, 2: string} 参数名（小写，失败为空串）、值、剩余文本（失败时为原文）
     */
    private static function consumeMediaParam(string $text): array
    {
        $rest = ltrim($text, " \t\n\x0B\f\r");
        if (!str_starts_with($rest, ';')) {
            return ['', '', $text];
        }
        $rest = ltrim(substr($rest, 1), " \t\n\x0B\f\r");
        [$param, $rest] = self::consumeToken($rest);
        $param = strtolower($param);
        if ($param === '') {
            return ['', '', $text];
        }
        $rest = ltrim($rest, " \t\n\x0B\f\r");
        if (!str_starts_with($rest, '=')) {
            return ['', '', $text];
        }
        $rest = ltrim(substr($rest, 1), " \t\n\x0B\f\r");
        [$value, $after] = self::consumeValue($rest);
        if ($value === '' && $after === $rest) {
            return ['', '', $text];
        }

        return [$param, $value, $after];
    }

    /**
     * @return array{0: string, 1: string}
     */
    private static function consumeToken(string $text): array
    {
        $length = strlen($text);
        $i = 0;
        while ($i < $length && self::isTokenChar($text[$i])) {
            $i++;
        }

        return [substr($text, 0, $i), substr($text, $i)];
    }

    /**
     * @return array{0: string, 1: string}
     */
    private static function consumeValue(string $text): array
    {
        if ($text === '' || $text[0] !== '"') {
            return self::consumeToken($text);
        }
        $buffer = '';
        $length = strlen($text);
        for ($i = 1; $i < $length; $i++) {
            $char = $text[$i];
            if ($char === '"') {
                return [$buffer, substr($text, $i + 1)];
            }
            // Go 把不必要的反斜杠转义（MSIE 的 Windows 路径）当字面反斜杠，只有 tspecials 前的 `\` 是转义
            if ($char === '\\' && $i + 1 < $length && str_contains(self::TSPECIALS, $text[$i + 1])) {
                $buffer .= $text[$i + 1];
                $i++;
                continue;
            }
            if ($char === "\r" || $char === "\n") {
                return ['', $text];
            }
            $buffer .= $char;
        }

        return ['', $text];
    }

    private static function isTokenChar(string $char): bool
    {
        $code = ord($char);

        return $code > 0x20 && $code < 0x7F && !str_contains(self::TSPECIALS, $char);
    }
}
