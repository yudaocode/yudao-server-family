<?php

declare(strict_types=1);

namespace app\system\captcha;

use app\framework\captcha\CaptchaEngine;
use app\framework\captcha\CaptchaFailure;
use app\framework\web\HttpRequest;
use app\framework\web\json\JsonBody;
use app\framework\web\Responses;
use OpenApi\Attributes as OA;
use think\Response;

final class CaptchaController
{
    /**
     * AJ CaptchaVO 的字段声明顺序。point、wordList、pointList 是结构字段，请求里不读取，check 回显为 null；Java 回显
     * 反序列化后的整个请求对象（只清空 browserInfo、clientUid）。Vue3 的 Verify 组件对 check 的响应只看 repCode，
     * 有意不回显这几个结构字段（php/AGENTS.md 第 13 节）。
     */
    private const array FIELDS = [
        'captchaId' => 'string',
        'projectCode' => 'string',
        'captchaType' => 'string',
        'captchaOriginalPath' => 'string',
        'captchaFontType' => 'string',
        'captchaFontSize' => 'int',
        'secretKey' => 'string',
        'originalImageBase64' => 'string',
        'point' => null,
        'jigsawImageBase64' => 'string',
        'wordList' => null,
        'pointList' => null,
        'pointJson' => 'string',
        'token' => 'string',
        'result' => 'bool',
        'captchaVerification' => 'string',
        'clientUid' => 'string',
        'ts' => 'long',
        'browserInfo' => null,
    ];

    public function __construct(private readonly CaptchaEngine $engine) {}

    /**
     * 获得验证码。一次部署只启用一种类型（aj.captcha.type），请求里的 captchaType 不参与分发。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(properties: [
        new OA\Property(property: 'captchaType', type: 'string'),
        new OA\Property(property: 'clientUid', type: 'string'),
        new OA\Property(property: 'ts', type: 'integer', format: 'int64'),
    ], type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(required: ['repCode', 'repMsg', 'repData', 'success'], properties: [
        new OA\Property(property: 'repCode', description: '0000 为成功', type: 'string'),
        new OA\Property(property: 'repMsg', type: ['string', 'null']),
        new OA\Property(property: 'repData', properties: [
            new OA\Property(property: 'secretKey', type: ['string', 'null']),
            new OA\Property(property: 'originalImageBase64', type: ['string', 'null']),
            new OA\Property(property: 'jigsawImageBase64', type: ['string', 'null']),
            new OA\Property(property: 'wordList', type: ['array', 'null'], items: new OA\Items(type: 'string')),
            new OA\Property(property: 'token', type: 'string'),
        ], type: ['object', 'null']),
        new OA\Property(property: 'success', type: 'boolean'),
    ], type: 'object')))]
    public function get(HttpRequest $request): Response
    {
        self::read($request);
        try {
            $generated = $this->engine->get();
        } catch (CaptchaFailure $failure) {
            return self::failure($failure);
        }
        $data = self::emptyVO();
        $data['secretKey'] = $generated['secretKey'];
        $data['originalImageBase64'] = $generated['originalImageBase64'];
        $data['jigsawImageBase64'] = $generated['jigsawImageBase64'];
        $data['wordList'] = $generated['wordList'];
        $data['token'] = $generated['token'];

        return self::success($data);
    }

    /**
     * 校验验证码。成功时回显请求并置 result=true，清空 browserInfo 与 clientUid（resetClientFlag）；
     * token 为 null 时按 `RUNNING:CAPTCHA:null` 查不到处理。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(required: ['pointJson', 'token'], properties: [
        new OA\Property(property: 'captchaType', type: 'string'),
        new OA\Property(property: 'pointJson', type: 'string'),
        new OA\Property(property: 'token', type: 'string'),
        new OA\Property(property: 'clientUid', type: 'string'),
        new OA\Property(property: 'ts', type: 'integer', format: 'int64'),
    ], type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(required: ['repCode', 'repMsg', 'repData', 'success'], properties: [
        new OA\Property(property: 'repCode', description: '0000 为成功', type: 'string'),
        new OA\Property(property: 'repMsg', type: ['string', 'null']),
        new OA\Property(property: 'repData', properties: [
            new OA\Property(property: 'token', type: ['string', 'null']),
            new OA\Property(property: 'pointJson', type: ['string', 'null']),
            new OA\Property(property: 'result', type: 'boolean'),
        ], type: ['object', 'null']),
        new OA\Property(property: 'success', type: 'boolean'),
    ], type: 'object')))]
    public function check(HttpRequest $request): Response
    {
        $req = self::read($request);
        try {
            $this->engine->check($req['token'] ?? 'null', $req['pointJson']);
        } catch (CaptchaFailure $failure) {
            return self::failure($failure);
        }
        $data = $req;
        $data['result'] = true;

        return self::success($data);
    }

    /**
     * @return array<string, mixed>
     */
    private static function read(HttpRequest $request): array
    {
        $types = array_filter(self::FIELDS, static fn(?string $type): bool => $type !== null);
        $bound = JsonBody::bind($request->jsonBody(), $types);
        $data = self::emptyVO();
        foreach ($bound as $name => $value) {
            $data[$name] = $value;
        }
        $data['result'] = $data['result'] === true;
        $data['clientUid'] = null;

        return $data;
    }

    /**
     * @return array<string, mixed>
     */
    private static function emptyVO(): array
    {
        $data = array_fill_keys(array_keys(self::FIELDS), null);
        $data['result'] = false;

        return $data;
    }

    /**
     * @param array<string, mixed> $data
     */
    private static function success(array $data): Response
    {
        return Responses::json(['repCode' => '0000', 'repMsg' => null, 'repData' => $data, 'success' => true]);
    }

    private static function failure(CaptchaFailure $failure): Response
    {
        return Responses::json(['repCode' => $failure->repCode, 'repMsg' => $failure->repMsg, 'repData' => null, 'success' => false]);
    }
}
