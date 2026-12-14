<?php

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * Quartz 解析与计算过程中 Java 抛出的运行时异常（下标越界、NumberFormatException、取空集合的 first() 等），
 * 消息为 Java 异常类的简单名。在 CronExpression 的入口转换成 InvalidCronException 或 CronComputeException。
 *
 * @internal 只供本目录使用
 */
final class JavaRuntimeError extends \Exception {}
