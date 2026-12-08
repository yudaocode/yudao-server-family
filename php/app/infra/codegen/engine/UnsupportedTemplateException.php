<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

/**
 * 首版不支持的前端类型或模板类型，由 Service 转成「功能未实现」。
 */
final class UnsupportedTemplateException extends \RuntimeException {}
