<?php

declare(strict_types=1);

namespace app\framework\web\binding;

/**
 * MultipartForm 的部件读取，按 Go mime/multipart（NextRawPart，不做传输编码解码）与 net/textproto 的规则：
 * - 第一个分隔行之前的前导文本跳过；分隔行是 `--boundary` 加可选的空格、制表符再换行，第一个分隔行只以 `\n` 结尾时
 *   整个请求按 `\n` 换行；结束行是 `--boundary--`（之后的文本忽略，可以没有换行）；
 * - 部件内容到下一个 `换行--boundary` 为止，且其后紧跟空白、换行、`--` 或正文结尾（否则是内容的一部分）；部件开头
 *   直接是 `--boundary` 时内容为空；没有找到分隔行就到了结尾时失败；
 * - 部件头按 textproto.ReadMIMEHeader：以空行结束，空格、制表符开头的行续接上一行，每行必须有 `:`，名称须是 token，
 *   值里不能有制表符以外的控制字符，名称按规范大小写，取值时同名取第一个。
 */
final class MultipartReader
{
    private const string TOKEN_SPECIALS = "!#$%&'*+-.^_`|~";

    private readonly int $length;
    private readonly string $dashBoundary;
    private string $nl = "\r\n";
    private int $pos = 0;
    private int $partsRead = 0;

    public function __construct(private readonly string $body, string $boundary)
    {
        $this->length = strlen($body);
        $this->dashBoundary = '--' . $boundary;
    }

    /**
     * @throws MultipartError
     */
    public function read(): MultipartForm
    {
        $values = [];
        $files = [];
        $postSize = 0;
        $count = 0;
        $dispositionInvalid = false;
        while (($headers = $this->nextPart()) !== null) {
            $disposition = self::header($headers, 'Content-Disposition');
            $part = MultipartDisposition::formDataPart($disposition);
            if ($part === null || strncasecmp(self::header($headers, 'Content-Type'), 'multipart/mixed', 15) === 0) {
                $this->skipPartBody();
                continue;
            }
            if (!$dispositionInvalid && !MultipartDisposition::springDispositionValid($disposition)) {
                $dispositionInvalid = true;
            }
            if ($count >= MultipartForm::MAX_PARTS) {
                throw new MultipartError(MultipartForm::ERROR_LIMIT);
            }
            $count++;
            $content = $this->readPartBody();
            if ($part['isFile']) {
                $files[] = ['field' => $part['name'], 'filename' => MultipartDisposition::springFilename($disposition), 'content' => $content];
                continue;
            }
            $postSize += strlen($part['name']) + 1 + strlen($content) + 1;
            if ($postSize > MultipartForm::MAX_POST_SIZE) {
                throw new MultipartError(MultipartForm::ERROR_LIMIT);
            }
            $values[$part['name']][] = $content;
        }
        if ($dispositionInvalid) {
            throw new MultipartError(MultipartForm::ERROR_DISPOSITION);
        }

        return MultipartForm::of($values, $files);
    }

    /**
     * Reader#nextPart：读到下一个分隔行并返回部件头；读到结束行时返回 null。
     *
     * @return list<array{0: string, 1: string}>|null
     * @throws MultipartError
     */
    private function nextPart(): ?array
    {
        $expectNewPart = false;
        while (true) {
            [$line, $eof] = $this->readLine();
            if ($eof && $this->isFinalBoundary($line)) {
                return null;
            }
            if ($eof) {
                throw new MultipartError(MultipartForm::ERROR_MALFORMED);
            }
            if ($this->isBoundaryDelimiterLine($line)) {
                $this->partsRead++;
                $this->checkHeaderSize();

                return $this->readHeaders();
            }
            if ($this->isFinalBoundary($line)) {
                return null;
            }
            if ($expectNewPart) {
                throw new MultipartError(MultipartForm::ERROR_MALFORMED);
            }
            if ($this->partsRead === 0) {
                continue;
            }
            if ($line === $this->nl) {
                $expectNewPart = true;
                continue;
            }

            throw new MultipartError(MultipartForm::ERROR_MALFORMED);
        }
    }

    /**
     * @return array{0: string, 1: bool} 一行（含结尾的 `\n`）与是否读到了正文结尾（这一行没有 `\n`）
     */
    private function readLine(): array
    {
        $index = strpos($this->body, "\n", $this->pos);
        if ($index === false) {
            $line = (string) substr($this->body, $this->pos);
            $this->pos = $this->length;

            return [$line, true];
        }
        $line = substr($this->body, $this->pos, $index - $this->pos + 1);
        $this->pos = $index + 1;

        return [$line, false];
    }

    private function isBoundaryDelimiterLine(string $line): bool
    {
        if (!str_starts_with($line, $this->dashBoundary)) {
            return false;
        }
        $rest = ltrim(substr($line, strlen($this->dashBoundary)), " \t");
        if ($this->partsRead === 0 && $rest === "\n") {
            $this->nl = "\n";
        }

        return $rest === $this->nl;
    }

    private function isFinalBoundary(string $line): bool
    {
        if (!str_starts_with($line, $this->dashBoundary . '--')) {
            return false;
        }
        $rest = ltrim(substr($line, strlen($this->dashBoundary) + 2), " \t");

        return $rest === '' || $rest === $this->nl;
    }

    /**
     * Tomcat MultipartStream#readHeaders：部件头从分隔行的下一行算起，按原始字节计，含结尾的空行。读到上限还没有结束就
     * 按超限失败，先于部件头的格式错误；正文先结束时留给 readHeaders 按格式错误处理。
     *
     * @throws MultipartError
     */
    private function checkHeaderSize(): void
    {
        // 从分隔行结尾的 \n 看起，没有部件头、直接是空行时也能匹配
        $window = substr($this->body, $this->pos - 1, MultipartForm::MAX_HEADER_BYTES + 1);
        if ($this->length - $this->pos > MultipartForm::MAX_HEADER_BYTES && preg_match('/\n\r?\n/', $window) !== 1) {
            throw new MultipartError(MultipartForm::ERROR_LIMIT);
        }
    }

    /**
     * textproto.Reader#ReadMIMEHeader。
     *
     * @return list<array{0: string, 1: string}>
     * @throws MultipartError
     */
    private function readHeaders(): array
    {
        if ($this->pos < $this->length && ($this->body[$this->pos] === ' ' || $this->body[$this->pos] === "\t")) {
            throw new MultipartError(MultipartForm::ERROR_MALFORMED);
        }
        $headers = [];
        while (true) {
            $line = $this->readHeaderLine();
            if ($line === '') {
                return $headers;
            }
            if (!str_contains($line, ':')) {
                throw new MultipartError(MultipartForm::ERROR_MALFORMED);
            }
            $line = trim($line, " \t");
            while ($this->pos < $this->length && ($this->body[$this->pos] === ' ' || $this->body[$this->pos] === "\t")) {
                while ($this->pos < $this->length && ($this->body[$this->pos] === ' ' || $this->body[$this->pos] === "\t")) {
                    $this->pos++;
                }
                $line .= ' ' . trim($this->readHeaderLine(), " \t");
            }
            [$key, $value] = explode(':', $line, 2);
            $canonical = self::canonicalKey($key);
            if ($canonical === null || preg_match('/[\x00-\x08\x0A-\x1F\x7F]/', $value) === 1) {
                throw new MultipartError(MultipartForm::ERROR_MALFORMED);
            }
            $headers[] = [$canonical, ltrim($value, " \t")];
        }
    }

    /**
     * 一行部件头，去掉结尾的 `\r\n` 或 `\n`；正文在部件头结束之前就结束时失败。
     *
     * @throws MultipartError
     */
    private function readHeaderLine(): string
    {
        [$line, $eof] = $this->readLine();
        if ($eof) {
            throw new MultipartError(MultipartForm::ERROR_MALFORMED);
        }
        $line = substr($line, 0, -1);

        return str_ends_with($line, "\r") ? substr($line, 0, -1) : $line;
    }

    /**
     * 读取当前部件的内容。超过单个部件上限时按超限（Go 用 LimitReader 读到上限加一个字节即失败），没有找到分隔行时
     * 按格式错误。
     *
     * @throws MultipartError
     */
    private function readPartBody(): string
    {
        $end = $this->partEnd();
        $size = ($end ?? $this->length) - $this->pos;
        if ($size > MultipartForm::MAX_ITEM_BYTES) {
            throw new MultipartError(MultipartForm::ERROR_LIMIT);
        }
        if ($end === null) {
            throw new MultipartError(MultipartForm::ERROR_MALFORMED);
        }
        $content = substr($this->body, $this->pos, $size);
        $this->pos = $end;

        return $content;
    }

    /**
     * 跳过不处理的部件（Go 在取下一个部件前丢弃剩余内容，读取错误不报，随后取分隔行时失败）。
     */
    private function skipPartBody(): void
    {
        $this->pos = $this->partEnd() ?? $this->length;
    }

    /**
     * Part#scanUntilBoundary：部件内容结束的位置，正文结束前没有分隔行时为 null。
     */
    private function partEnd(): ?int
    {
        $start = $this->pos;
        $searchFrom = $start;
        if (substr_compare($this->body, $this->dashBoundary, $start, strlen($this->dashBoundary)) === 0) {
            if ($this->matchAfterPrefix($start + strlen($this->dashBoundary))) {
                return $start;
            }
            $searchFrom = $start + strlen($this->dashBoundary);
        }
        $nlDashBoundary = $this->nl . $this->dashBoundary;
        while (true) {
            $index = strpos($this->body, $nlDashBoundary, $searchFrom);
            if ($index === false) {
                return null;
            }
            if ($this->matchAfterPrefix($index + strlen($nlDashBoundary))) {
                return $index;
            }
            $searchFrom = $index + strlen($nlDashBoundary);
        }
    }

    /**
     * matchAfterPrefix：分隔符之后是正文结尾、空白、换行或 `--` 时才是分隔行。
     */
    private function matchAfterPrefix(int $after): bool
    {
        if ($after >= $this->length) {
            return true;
        }
        $char = $this->body[$after];
        if ($char === ' ' || $char === "\t" || $char === "\r" || $char === "\n") {
            return true;
        }

        return $char === '-' && $after + 1 < $this->length && $this->body[$after + 1] === '-';
    }

    /**
     * textproto 规范化的头名称（首字母与 `-` 之后的字母大写，其余小写）；为空或含非 token 字符时为 null。
     */
    private static function canonicalKey(string $key): ?string
    {
        if ($key === '') {
            return null;
        }
        $length = strlen($key);
        for ($i = 0; $i < $length; $i++) {
            if (!ctype_alnum($key[$i]) && !str_contains(self::TOKEN_SPECIALS, $key[$i])) {
                return null;
            }
        }

        return implode('-', array_map(static fn(string $word): string => ucfirst(strtolower($word)), explode('-', $key)));
    }

    /**
     * @param list<array{0: string, 1: string}> $headers
     */
    private static function header(array $headers, string $name): string
    {
        foreach ($headers as [$key, $value]) {
            if ($key === $name) {
                return $value;
            }
        }

        return '';
    }
}
