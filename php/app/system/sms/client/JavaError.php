<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 带 Java 异常类名的错误（同 Go `sms.JavaError`）：getMessage() 为 ExceptionUtil.getRootCauseMessage 的「类名: 消息」，
 * 用于 Java 里由 Assert、空指针、解析失败等抛出、文案确定的异常。模板校验时这段文案进 1_002_012_002 的原因。
 */
final class JavaError extends \RuntimeException
{
    public function __construct(
        public readonly string $javaClass,
        public readonly string $javaMessage,
    ) {
        parent::__construct($javaClass . ': ' . $javaMessage);
    }

    public static function illegalArgument(string $message): self
    {
        return new self('IllegalArgumentException', $message);
    }

    public static function nullPointer(string $message): self
    {
        return new self('NullPointerException', $message);
    }

    public static function json(string $message): self
    {
        return new self('JSONException', $message);
    }

    public static function numberFormat(string $message): self
    {
        return new self('NumberFormatException', $message);
    }

    /**
     * 强转 JSONObject 失败（Hutool JSONArray#getJSONObject、回调数组元素）。
     */
    public static function castToObject(string $from): self
    {
        return new self('ClassCastException', 'class ' . $from . ' cannot be cast to class cn.hutool.json.JSONObject');
    }
}
