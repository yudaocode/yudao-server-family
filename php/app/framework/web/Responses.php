<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\common\exception\GlobalErrorCode;
use app\framework\common\exception\ServiceException;
use app\framework\web\json\Json;
use Psr\Log\LoggerInterface;
use think\Response;

/**
 * 统一 JSON 响应（Java CommonResult，字段顺序 code、data、msg，HTTP 200，Content-Type: application/json）。
 */
final class Responses
{
    public static function success(mixed $data): Response
    {
        return self::json(['code' => 0, 'data' => $data, 'msg' => '']);
    }

    public static function error(int $code, string $msg): Response
    {
        return self::json(['code' => $code, 'data' => null, 'msg' => $msg]);
    }

    /**
     * 把异常转成响应：业务异常原样返回 code/msg，其它异常记日志（只记方法与路径，不带查询串）后返回 500「系统异常」
     * （Java GlobalExceptionHandler#defaultExceptionHandler）。
     */
    public static function fromThrowable(\Throwable $e, HttpRequest $request, LoggerInterface $logger): Response
    {
        $request->context()->exceptionRendered = true;
        if ($e instanceof ServiceException) {
            return self::error($e->errorCode, $e->errorMsg);
        }
        $logger->error('系统异常', [
            'method' => $request->method(),
            'path' => $request->requestPath(),
            'exception' => $e::class . ': ' . $e->getMessage() . ' @ ' . $e->getFile() . ':' . $e->getLine(),
        ]);
        $error = GlobalErrorCode::internalServerError();

        return self::error($error->code, $error->msg);
    }

    /**
     * @param array<string, mixed> $body
     */
    public static function json(array $body, int $status = 200): Response
    {
        return Response::create(Json::encode($body), 'html', $status)
            ->header(['Content-Type' => 'application/json']);
    }
}
