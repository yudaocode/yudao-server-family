<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\MixedCells;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\json\RawJson;
use app\framework\web\PageParam;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class SmsLogController
{
    public function __construct(
        private readonly SmsSendService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    /**
     * SmsLogPageReqVO（@Valid）：channelId、templateId、mobile、sendStatus、sendTime、receiveStatus、receiveTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'channelId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'templateId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'mobile', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'sendStatus', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'sendTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'receiveStatus', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'receiveTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(SmsLogDO::class, page: true)]
    public function getSmsLogPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $filter = [
            'channelId' => $binder->long('channelId'),
            'templateId' => $binder->long('templateId'),
            'mobile' => $binder->string('mobile'),
            'sendStatus' => $binder->int('sendStatus'),
            'sendTime' => $binder->timeRange('sendTime', QueryBinder::FORMAT_FIRST),
            'receiveStatus' => $binder->int('receiveStatus'),
            'receiveTime' => $binder->timeRange('receiveTime', QueryBinder::FORMAT_FIRST),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getSmsLogPage($page, $filter);

        return Responses::success(PageResult::of($total, $rows, static fn(SmsLogDO $log): array => $log->toRespVO()));
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(SmsLogDO::class)]
    public function getSmsLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getSmsLog($id)?->toRespVO());
    }

    /**
     * 短信日志.xls，工作表「数据」；SmsLogPageReqVO（@Valid），pageSize 取 PAGE_SIZE_NONE 查全部。短信参数列是 JsonConvert
     * （JsonUtils#toJsonString）；验证码模板的验证码与分页接口一样遮蔽。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'channelId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'templateId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'mobile', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'sendStatus', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'sendTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'receiveStatus', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'receiveTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportSmsLogExcel(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $filter = [
            'channelId' => $binder->long('channelId'),
            'templateId' => $binder->long('templateId'),
            'mobile' => $binder->string('mobile'),
            'sendStatus' => $binder->int('sendStatus'),
            'sendTime' => $binder->timeRange('sendTime', QueryBinder::FORMAT_FIRST),
            'receiveStatus' => $binder->int('receiveStatus'),
            'receiveTime' => $binder->timeRange('receiveTime', QueryBinder::FORMAT_FIRST),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [, $rows] = $this->service->getSmsLogPage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $filter);
        $sheet = new Sheet('数据', [
            '编号', '短信渠道编号', '短信渠道编码', '模板编号', '模板编码', '短信类型', '短信内容', '短信参数', '短信 API 的模板编号', '手机号',
            '用户编号', '用户类型', '发送状态', '发送时间', '短信 API 发送结果的编码', '短信 API 发送失败的提示',
            '短信 API 发送返回的唯一请求 ID', '短信 API 发送返回的序号', '接收状态', '接收时间', 'API 接收结果的编码',
            'API 接收结果的说明', '创建时间',
        ]);
        foreach ($rows as $log) {
            $vo = $log->toRespVO();
            $params = $vo['templateParams'];
            $sheet->add(
                Cell::long($log->id),
                Cell::long($log->channelId),
                Cell::text($log->channelCode),
                Cell::long($log->templateId),
                Cell::text($log->templateCode),
                DictConvert::cell($this->dicts, DictTypes::SMS_TEMPLATE_TYPE, $log->templateType),
                MixedCells::text($vo['templateContent']),
                Cell::text($params instanceof RawJson ? $params->json : null),
                Cell::text($log->apiTemplateId),
                Cell::text($log->mobile),
                Cell::long($log->userId),
                DictConvert::cell($this->dicts, DictTypes::USER_TYPE, $log->userType),
                DictConvert::cell($this->dicts, DictTypes::SMS_SEND_STATUS, $log->sendStatus),
                Cell::dateTime($log->sendTime),
                Cell::text($log->apiSendCode),
                Cell::text($log->apiSendMsg),
                Cell::text($log->apiRequestId),
                Cell::text($log->apiSerialNo),
                DictConvert::cell($this->dicts, DictTypes::SMS_RECEIVE_STATUS, $log->receiveStatus),
                Cell::dateTime($log->receiveTime),
                Cell::text($log->apiReceiveCode),
                Cell::text($log->apiReceiveMsg),
                Cell::dateTime($log->createTime),
            );
        }

        return ExcelResponses::write('短信日志.xls', $sheet);
    }
}
