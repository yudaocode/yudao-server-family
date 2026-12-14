<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 执行日志里失败的结果文本：Java `ExceptionUtil.getRootCauseMessage`（Hutool）——沿 cause 链取最内层异常，写成
 * `类简称: 消息`（`e.getClass().getSimpleName() + ": " + e.getMessage()`）。PHP 对应 getPrevious() 链与不带命名空间的类名；
 * Java 的 null 消息会写成 `null`，PHP 的异常消息没有 null，空消息写成空串（`类简称: `）。
 */
final class RootCauseMessage
{
    public static function of(\Throwable $e): string
    {
        $root = $e;
        $depth = 0;
        while (($previous = $root->getPrevious()) !== null && $depth++ < 64) {
            $root = $previous;
        }
        $class = $root::class;
        $nul = strpos($class, "\0"); // 匿名类的名字后面带着定义位置
        if ($nul !== false) {
            $class = substr($class, 0, $nul);
        }
        $position = strrpos($class, '\\');
        $simple = $position === false ? $class : substr($class, $position + 1);

        return $simple . ': ' . $root->getMessage();
    }
}
