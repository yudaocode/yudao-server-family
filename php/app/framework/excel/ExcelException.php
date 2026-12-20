<?php

declare(strict_types=1);

namespace app\framework\excel;

/**
 * Excel 读写失败（Java Fesod 与 POI 抛出的各类异常）：不是业务异常，接口按系统异常响应。
 */
final class ExcelException extends \RuntimeException {}
