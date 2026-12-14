<?php

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * Quartz 的 ParseException，消息为 Quartz 原文。在 CronExpression::parse 转换成 InvalidCronException。
 *
 * @internal 只供本目录使用
 */
final class QuartzParseError extends \Exception {}
