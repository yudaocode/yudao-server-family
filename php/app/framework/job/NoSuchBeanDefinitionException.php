<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 处理器名没有登记。类简称与文案同 Spring 的 NoSuchBeanDefinitionException（`getBean(name)` 找不到时），执行日志的结果因此是
 * `NoSuchBeanDefinitionException: No bean named 'x' available`，同 Java 的 getRootCauseMessage。
 */
final class NoSuchBeanDefinitionException extends \RuntimeException
{
    public function __construct(string $handlerName)
    {
        parent::__construct("No bean named '" . $handlerName . "' available");
    }
}
