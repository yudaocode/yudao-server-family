<?php

declare(strict_types=1);

namespace app\framework\common\exception;

/**
 * 业务异常，对应 Java ServiceException：由统一的异常处理原样返回 code 与 msg（HTTP 200）。
 */
final class ServiceException extends \RuntimeException
{
    public function __construct(
        public readonly int $errorCode,
        public readonly string $errorMsg,
    ) {
        parent::__construct('[' . $errorCode . '] ' . $errorMsg);
    }

    /**
     * 按错误码构造，文案里的 {} 依次替换为参数（Java ServiceExceptionUtil.exception）。
     */
    public static function of(ErrorCode $code, string|int ...$args): self
    {
        return new self($code->code, self::format($code->msg, array_values($args)));
    }

    /**
     * 指定数值和文案（Java ServiceExceptionUtil.exception0）。
     */
    public static function raw(int $code, string $msg): self
    {
        return new self($code, $msg);
    }

    /**
     * 参数校验失败：请求参数不正确:{message}。
     */
    public static function invalidParam(string $message): self
    {
        return new self(400, '请求参数不正确:' . $message);
    }

    /**
     * MissingServletRequestParameterException：请求参数缺失:{name}。
     */
    public static function missingParam(string $name): self
    {
        return new self(400, '请求参数缺失:' . $name);
    }

    /**
     * HttpMessageNotReadableException 的类型错误分支：请求参数类型错误[:{detail}]。
     */
    public static function typeMismatch(string $detail = ''): self
    {
        return new self(400, $detail === '' ? '请求参数类型错误' : '请求参数类型错误:' . $detail);
    }

    /**
     * @param list<string|int> $args
     */
    private static function format(string $pattern, array $args): string
    {
        $result = '';
        $rest = $pattern;
        foreach ($args as $arg) {
            $index = strpos($rest, '{}');
            if ($index === false) {
                break;
            }
            $result .= substr($rest, 0, $index) . $arg;
            $rest = substr($rest, $index + 2);
        }

        return $result . $rest;
    }
}
