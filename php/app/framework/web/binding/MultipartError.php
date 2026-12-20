<?php

declare(strict_types=1);

namespace app\framework\web\binding;

/**
 * multipart 解析失败，消息是 MultipartForm 的固定分类之一（不含请求内容）。
 */
final class MultipartError extends \Exception {}
