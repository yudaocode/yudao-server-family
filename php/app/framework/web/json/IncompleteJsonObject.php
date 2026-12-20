<?php

declare(strict_types=1);

namespace app\framework\web\json;

use app\framework\web\HttpRequest;

/**
 * 根对象没有完整解析（残缺或有语法错误）时 JsonBody::decode 的结果：按 Jackson 逐个记号绑定的先后，保留出错位置之前
 * 已完整读出的成员，以及出错时正在读的、值以 `{`、`[` 开始的成员（pending）。
 *
 * Jackson（Java 9be291b，GlobalExceptionHandler）对 `{"username":[]`、`{"username":"a","password":[` 这类请求体先在成员值
 * 的起始记号上按目标类型判定，`String` 等不收对象、数组时报 MismatchedInputException（「请求参数类型错误:字段」），不再往后
 * 读；目标类型收这种值、或之前的成员都正常时才遇到语法错误（系统异常）。之前完整的成员同样按顺序先转换，转换失败
 * （如 Integer 收到 "abc"）先报。实跑证据见 e2e/php/test_php_json_root.py 的 JAVA_CONTAINER。
 *
 * 只经 JsonBody::eachMember 读取（JsonBody::bind 与自行转换嵌套结构的 CodegenUpdateReqVO 共用这一个入口）：按文档顺序
 * 交出已读出的成员，再交出 pending，调用方转换都没有出错时抛出原来的语法错误。只有 HTTP 请求体的 DTO 绑定会拿到它
 * （HttpRequest::jsonBody）；读库里 JSON 等其它调用方用 JsonBody::decode 的 $recover = false，残缺时直接抛语法错误。
 *
 * 继承 stdClass 是为了不改动 DTO 的 `fromJson(\stdClass)` 签名（f12cbfe 复核指出的可维护性问题，按此限定范围）：读、
 * 判断、写任何属性都抛原错误；但 get_object_vars、property_exists、foreach、json_encode 看到的是空对象而不报错，所以
 * 请求体的成员只能经 JsonBody::eachMember / bind 读取，不要直接遍历。
 */
final class IncompleteJsonObject extends \stdClass
{
    /**
     * @param array<string, mixed> $members 出错前已完整读出的成员（同名成员最后一个生效）
     * @param array{0: string, 1: \stdClass|list<mixed>}|null $pending 出错时正在读的成员名与它的空容器（只表示种类）
     */
    private function __construct(
        private readonly array $members,
        private readonly ?array $pending,
        private readonly \RuntimeException $error,
    ) {}

    /**
     * 按 Jackson 读根对象的顺序扫描成员：成员名、冒号、值（对象和数组按括号配对后整体解码，标量按记号解码）、逗号。
     * 根不是对象、或扫描到对象结束（错误不在成员里）时返回 null，由调用方抛原错误。
     */
    public static function recover(string $body, \RuntimeException $error): ?self
    {
        $length = strlen($body);
        $i = strspn($body, " \t\r\n");
        if (($body[$i] ?? '') !== '{') {
            return null;
        }
        $members = [];
        $i++;
        for ($first = true; ; $first = false) {
            $i += strspn($body, " \t\r\n", $i);
            if ($first && ($body[$i] ?? '') === '}') {
                return null;
            }
            $nameEnd = ($body[$i] ?? '') === '"' ? JsonBody::stringEnd($body, $i) : null;
            $name = $nameEnd === null ? null : json_decode(substr($body, $i, $nameEnd - $i));
            if (!is_string($name)) {
                return new self($members, null, $error);
            }
            $i = (int) $nameEnd;
            $i += strspn($body, " \t\r\n", $i);
            if (($body[$i] ?? '') !== ':') {
                return new self($members, null, $error);
            }
            $i++;
            $i += strspn($body, " \t\r\n", $i);
            $start = $body[$i] ?? '';
            if ($start === '{' || $start === '[') {
                $end = self::containerEnd($body, $i);
                $value = $end === null ? null : self::decodeValue(substr($body, $i, $end - $i));
                if ($value === null) {
                    return new self($members, [$name, $start === '{' ? new \stdClass() : []], $error);
                }
            } else {
                $end = $start === '"' ? JsonBody::stringEnd($body, $i) : $i + strcspn($body, ",}] \t\r\n", $i);
                $value = $end === null || $end === $i ? null : self::decodeValue(substr($body, $i, $end - $i));
                if ($value === null) {
                    return new self($members, null, $error);
                }
            }
            $members[$name] = $value[0];
            $i = (int) $end;
            $i += strspn($body, " \t\r\n", $i);
            if ($i < $length && $body[$i] === ',') {
                $i++;

                continue;
            }

            return ($body[$i] ?? '') === '}' ? null : new self($members, null, $error);
        }
    }

    /**
     * JsonBody::eachMember：按文档顺序交出已读出的成员，再交出 pending（调用方按目标类型判定，不收这种容器时报类型错误），
     * 都通过时抛出原来的语法错误。
     *
     * @param \Closure(string, mixed): void $visit
     */
    public function visit(\Closure $visit): never
    {
        foreach ($this->members as $name => $value) {
            $visit((string) $name, $value);
        }
        if ($this->pending !== null) {
            $visit($this->pending[0], $this->pending[1]);
        }

        throw $this->error;
    }

    /**
     * 出错前已完整读出的成员，按文档顺序（单测核对扫描结果用；绑定一律经 JsonBody::eachMember）。
     *
     * @return array<string, mixed>
     */
    public function members(): array
    {
        return $this->members;
    }

    /**
     * @return array{0: string, 1: \stdClass|list<mixed>}|null
     */
    public function pending(): ?array
    {
        return $this->pending;
    }

    public function error(): \RuntimeException
    {
        return $this->error;
    }

    public function __get(string $name): never
    {
        throw $this->error;
    }

    public function __isset(string $name): never
    {
        throw $this->error;
    }

    public function __set(string $name, mixed $value): never
    {
        throw $this->error;
    }

    public function __unset(string $name): never
    {
        throw $this->error;
    }

    /**
     * 从 `{`、`[` 开始按括号与字符串配对到结束括号之后；没有配对完整时为 null。
     */
    private static function containerEnd(string $body, int $start): ?int
    {
        $depth = 0;
        $length = strlen($body);
        for ($i = $start; $i < $length; $i++) {
            $char = $body[$i];
            if ($char === '"') {
                $end = JsonBody::stringEnd($body, $i);
                if ($end === null) {
                    return null;
                }
                $i = $end - 1;
            } elseif ($char === '{' || $char === '[') {
                $depth++;
            } elseif (($char === '}' || $char === ']') && --$depth === 0) {
                return $i + 1;
            }
        }

        return null;
    }

    /**
     * 解码一个完整的值，超出 64 位的整数照 JsonBody::decode 标记；不合法时为 null。
     *
     * @return array{0: mixed}|null
     */
    private static function decodeValue(string $text): ?array
    {
        try {
            $value = json_decode($text, false, 1000, JSON_THROW_ON_ERROR);
            if (preg_match('/\d{19}/', $text) === 1) {
                $value = JsonBody::markBigIntegers($value, json_decode($text, false, 1000, JSON_THROW_ON_ERROR | JSON_BIGINT_AS_STRING));
            }
        } catch (\JsonException) {
            return null;
        }

        return [$value];
    }
}
