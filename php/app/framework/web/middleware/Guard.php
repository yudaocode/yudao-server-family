<?php

declare(strict_types=1);

namespace app\framework\web\middleware;

use app\framework\common\exception\GlobalErrorCode;
use app\framework\web\Access;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use Psr\Log\LoggerInterface;
use think\Response;

/**
 * 路由中间件：按路由登记的访问规则做登录、租户与切换租户校验。权限码在 Controller 取完参数后判定
 * （WebSecurity::authorize / tenantScope）；Controller 正常返回时仍未判定按缺陷处理：记 ERROR 日志，丢弃处理结果、
 * 返回 500 系统异常，不把未经授权的数据交给调用方（失败关闭，Go 只记日志）。取参或校验阶段抛出的异常已由
 * ExceptionHandle 转成错误响应（如 400 参数不正确），与 Java 先校验参数、再进方法拦截一致，照常返回。
 */
final class Guard
{
    public function __construct(
        private readonly WebSecurity $security,
        private readonly LoggerInterface $logger,
    ) {}

    public function handle(HttpRequest $request, \Closure $next, Access $access): Response
    {
        $failure = $this->security->guard($request, $access);
        if ($failure !== null) {
            return $failure;
        }
        $response = $next($request);
        $context = $request->context();
        if ($context->pendingPermissions !== null && !$context->exceptionRendered) {
            $this->logger->error('Controller 没有判定权限码', ['path' => $request->requestPath()]);
            $error = GlobalErrorCode::internalServerError();

            return Responses::error($error->code, $error->msg);
        }

        return $response;
    }
}
