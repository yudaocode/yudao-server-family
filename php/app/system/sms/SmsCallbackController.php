<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\exception\ServiceException;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\system\sms\client\JavaLang;
use think\Response;

final class SmsCallbackController
{
    /** 回调请求体的上限（同 Go）。 */
    private const int BODY_LIMIT = 2 << 20;

    public function __construct(private readonly SmsSendService $service) {}

    public function receiveAliyunSmsStatus(HttpRequest $request): Response
    {
        return $this->receive($request, SmsConstants::CHANNEL_ALIYUN, false);
    }

    public function receiveTencentSmsStatus(HttpRequest $request): Response
    {
        return $this->receive($request, SmsConstants::CHANNEL_TENCENT, false);
    }

    public function receiveHuaweiSmsStatus(HttpRequest $request): Response
    {
        return $this->receive($request, SmsConstants::CHANNEL_HUAWEI, true);
    }

    public function receiveQiniuSmsStatus(HttpRequest $request): Response
    {
        return $this->receive($request, SmsConstants::CHANNEL_QINIU, true);
    }

    /**
     * 回调免登录、免租户。阿里云、腾讯云用 ServletUtils.getBody（空请求体按空串交给解析，解析失败为系统异常）；华为云、
     * 七牛云用 `@RequestBody String`（空请求体报「请求参数类型错误: request body 缺失」）。表单 POST 的请求体已由 API 日志
     * 按参数表读走（Java 的 ApiAccessLogFilter 同样先取参数）：`@RequestBody` 读到按参数表重新拼成的请求体，getBody 读到
     * 空串（同 Go）。
     */
    private function receive(HttpRequest $request, string $channelCode, bool $requiredBody): Response
    {
        $form = self::formPostBody($request);
        if ($form !== null) {
            $body = $requiredBody ? $form : '';
        } else {
            $body = $request->rawBody();
            if (strlen($body) > self::BODY_LIMIT) {
                throw ServiceException::raw(400, '请求体过大，请调整后重试');
            }
        }
        if ($requiredBody && $body === '') {
            throw ServiceException::raw(400, '请求参数类型错误: request body 缺失');
        }
        $this->service->receiveSmsStatus($channelCode, $body);

        return Responses::success(true);
    }

    /**
     * POST 的 application/x-www-form-urlencoded 请求：按参数表（查询串在前、表单在后）重新拼成 `名=值&…`，名与值按
     * URLEncoder.encode；其它请求为 null。
     */
    private static function formPostBody(HttpRequest $request): ?string
    {
        if ($request->method() !== 'POST' || !str_contains($request->headerValue('content-type'), 'application/x-www-form-urlencoded')) {
            return null;
        }
        $pairs = [];
        foreach ($request->parameters()->toArray() as $name => $values) {
            foreach ($values as $value) {
                $pairs[] = JavaLang::urlEncode((string) $name) . '=' . JavaLang::urlEncode($value);
            }
        }

        return implode('&', $pairs);
    }
}
