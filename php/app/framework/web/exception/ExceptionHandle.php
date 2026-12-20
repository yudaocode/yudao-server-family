<?php

declare(strict_types=1);

namespace app\framework\web\exception;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\web\ApiLogs;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use Psr\Log\LoggerInterface;
use think\exception\Handle;
use think\Request;
use think\Response;

/**
 * ThinkPHP 的统一异常处理：全部转成 Java 的 JSON 响应，不输出框架的调试页与堆栈。
 */
class ExceptionHandle extends Handle
{
    public function report(\Throwable $exception): void
    {
        // 由 render 统一记录（只记路径），不走 ThinkPHP 的日志通道
    }

    public function render(Request $request, \Throwable $e): Response
    {
        /** @var HttpRequest $request */
        $logger = $this->app->make(LoggerInterface::class);
        $response = Responses::fromThrowable($e, $request, $logger);
        if (!$e instanceof ServiceException) {
            // GlobalExceptionHandler#defaultExceptionHandler 写 API 错误日志（没有开关），由 ApiAccessLog 在响应发出后写入
            try {
                $config = $this->app->make(YudaoConfig::class);
                assert($config instanceof YudaoConfig);
                $request->context()->apiErrorLog = ApiLogs::errorRecord($request, $e, $config->now());
            } catch (\Throwable $failure) {
                $logger->error('生成 API 错误日志失败', ['exception' => $failure::class]);
            }
        }

        return $response;
    }
}
