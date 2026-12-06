<?php

declare(strict_types=1);

namespace app\framework\web\middleware;

use app\framework\web\Access;
use app\framework\web\HttpRequest;
use app\framework\web\WebSecurity;
use Psr\Log\LoggerInterface;
use think\Response;

/**
 * 路由中间件：按路由登记的访问规则做登录、租户与切换租户校验；请求结束时权限码仍未判定按缺陷记 ERROR 日志。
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
        if ($request->context()->pendingPermissions !== null && $response->getCode() === 200) {
            $this->logger->error('Controller 没有判定权限码', ['path' => $request->requestPath()]);
        }

        return $response;
    }
}
