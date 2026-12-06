<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\exception\ServiceException;

/**
 * Servlet 参数表：自己解析原始 QUERY_STRING 与 application/x-www-form-urlencoded 请求体。
 *
 * 不用 $_GET / $_POST 及以它们为来源的框架取参：PHP 会把参数名里的点号和空格改成下划线（`a.b` 变成 `a_b`），
 * Vue3 qs `allowDots` 发出的点号写法就丢了（php/AGENTS.md 第 4 节）。参数名原样保留（含 `ids[0]` 这类下标），
 * 同名参数按出现顺序收集，`+` 解码为空格（Tomcat Parameters#processParameters）。
 */
final class Params
{
    /** 参数个数上限（Tomcat Connector maxParameterCount 默认 1000）。 */
    public const int MAX_PARAMETERS = 1000;

    /** 表单体上限（Tomcat maxPostSize 默认 2 MiB）。 */
    public const int MAX_FORM_BYTES = 2 * 1024 * 1024;

    /**
     * @param array<string, list<string>> $values 参数名 → 按出现顺序的取值
     */
    public function __construct(private readonly array $values) {}

    /**
     * 解析 `a=1&b=2&a=3` 形式的文本。超过参数个数上限时多出的参数丢弃（Tomcat 记日志后忽略）。
     */
    public static function parse(string $text): self
    {
        $values = [];
        $count = 0;
        if ($text === '') {
            return new self([]);
        }
        foreach (explode('&', $text) as $pair) {
            if ($pair === '') {
                continue;
            }
            if (++$count > self::MAX_PARAMETERS) {
                break;
            }
            $index = strpos($pair, '=');
            $name = urldecode($index === false ? $pair : substr($pair, 0, $index));
            $value = $index === false ? '' : urldecode(substr($pair, $index + 1));
            if ($name === '') {
                continue;
            }
            $values[$name][] = $value;
        }

        return new self($values);
    }

    /**
     * 查询串在前、请求体参数在后合并（Servlet getParameterValues 的顺序）。
     */
    public function merge(self $other): self
    {
        $values = $this->values;
        foreach ($other->values as $name => $items) {
            foreach ($items as $item) {
                $values[$name][] = $item;
            }
        }

        return new self($values);
    }

    public function has(string $name): bool
    {
        return isset($this->values[$name]);
    }

    /**
     * 第一个取值（Servlet getParameter），没有时为 null。
     */
    public function first(string $name): ?string
    {
        return $this->values[$name][0] ?? null;
    }

    /**
     * @return list<string>
     */
    public function all(string $name): array
    {
        return $this->values[$name] ?? [];
    }

    /**
     * @return array<string, list<string>>
     */
    public function toArray(): array
    {
        return $this->values;
    }

    /**
     * `@RequestParam String`（必填）：缺参报「请求参数缺失:名」；多个同名值按 Spring 以逗号连接。
     */
    public function requiredString(string $name): string
    {
        if (!$this->has($name)) {
            throw ServiceException::missingParam($name);
        }

        return implode(',', $this->all($name));
    }

    /**
     * `@RequestParam(required = false) String`：缺参为 null。
     */
    public function optionalString(string $name): ?string
    {
        return $this->has($name) ? implode(',', $this->all($name)) : null;
    }

    /**
     * `@RequestParam(defaultValue = …) String`：缺参或空串取默认值。
     */
    public function stringOrDefault(string $name, string $default): string
    {
        $value = $this->optionalString($name);

        return ($value === null || $value === '') ? $default : $value;
    }

    /**
     * `@RequestParam Long`（必填）：缺参报缺失；类型错误按 Spring MethodArgumentTypeMismatchException 的文案。
     */
    public function requiredLong(string $name): int
    {
        if (!$this->has($name)) {
            throw ServiceException::missingParam($name);
        }
        $values = $this->all($name);
        $raw = count($values) === 1 ? $values[0] : implode(',', $values);
        $sourceType = count($values) === 1 ? 'java.lang.String' : 'java.lang.String[]';
        $trimmed = trim($raw);
        if ($trimmed === '') {
            throw ServiceException::missingParam($name);
        }
        if (preg_match('/^[+-]?\d{1,19}$/', $trimmed) !== 1 || !self::fitsLong($trimmed)) {
            throw ServiceException::typeMismatch("Method parameter '" . $name . "': Failed to convert value of type '"
                . $sourceType . "' to required type 'java.lang.Long'; For input string: \"" . $trimmed . '"');
        }

        return (int) $trimmed;
    }

    private static function fitsLong(string $digits): bool
    {
        $negative = str_starts_with($digits, '-');
        $digits = ltrim($digits, '+-');
        $digits = ltrim($digits, '0');
        $limit = $negative ? '9223372036854775808' : '9223372036854775807';

        return strlen($digits) < 19 || (strlen($digits) === 19 && strcmp($digits, $limit) <= 0);
    }
}
