<?php

declare(strict_types=1);

namespace app\framework\websocket\workerman;

use app\framework\web\binding\Params;

/**
 * 网关收到的 HTTP/1.x 请求头（请求行与头字段）。网关的三个接口都不读请求体，响应后关闭连接，所以不解析请求体。
 */
final readonly class HttpHead
{
    /** 请求头上限（与 Tomcat maxHttpHeaderSize 的 8 KB 同量级，留出代理附加的头）。 */
    public const int MAX_BYTES = 16384;

    /**
     * @param array<string, list<string>> $headers 小写头名 → 按出现顺序的取值
     */
    public function __construct(
        public string $method,
        public string $path,
        public string $query,
        public array $headers,
    ) {}

    /**
     * 从缓冲区头部解析请求头。数据不足返回 null；格式错误或超过上限抛 \InvalidArgumentException。
     *
     * @return array{self, int}|null 请求头与占用的字节数
     */
    public static function parse(string $buffer): ?array
    {
        $end = strpos($buffer, "\r\n\r\n");
        if ($end === false) {
            if (strlen($buffer) > self::MAX_BYTES) {
                throw new \InvalidArgumentException('请求头过大');
            }

            return null;
        }
        if ($end > self::MAX_BYTES) {
            throw new \InvalidArgumentException('请求头过大');
        }
        $lines = explode("\r\n", substr($buffer, 0, $end));
        if (preg_match('#^([A-Z]{1,16}) (/\S*) HTTP/1\.[01]\z#', $lines[0], $matches) !== 1) {
            throw new \InvalidArgumentException('请求行格式错误');
        }
        $target = $matches[2];
        $question = strpos($target, '?');
        $headers = [];
        foreach (array_slice($lines, 1) as $line) {
            if (preg_match('/^([!#$%&\'*+\-.^_`|~0-9A-Za-z]+):[ \t]*(.*?)[ \t]*\z/', $line, $header) !== 1) {
                throw new \InvalidArgumentException('请求头格式错误');
            }
            $headers[strtolower($header[1])][] = $header[2];
        }

        return [
            new self(
                $matches[1],
                $question === false ? $target : substr($target, 0, $question),
                $question === false ? '' : substr($target, $question + 1),
                $headers,
            ),
            $end + 4,
        ];
    }

    /**
     * 第一个同名请求头（HttpServletRequest#getHeader），没有时为空串。
     */
    public function header(string $name): string
    {
        return $this->headers[strtolower($name)][0] ?? '';
    }

    /**
     * 同名请求头的全部取值，以逗号连接。
     */
    public function headerAll(string $name): string
    {
        return implode(',', $this->headers[strtolower($name)] ?? []);
    }

    public function queryParams(): Params
    {
        return Params::parse($this->query);
    }
}
