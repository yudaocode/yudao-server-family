<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\enums\CommonStatus;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class SmsTemplateController
{
    public function __construct(
        private readonly SmsTemplateService $service,
        private readonly SmsSendService $sender,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[RequestVO(SmsTemplateSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createSmsTemplate(HttpRequest $request): Response
    {
        $req = SmsTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createSmsTemplate(WebSecurity::operator($request), $req));
    }

    #[RequestVO(SmsTemplateSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateSmsTemplate(HttpRequest $request): Response
    {
        $req = SmsTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateSmsTemplate(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteSmsTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteSmsTemplate(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteSmsTemplateList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteSmsTemplateList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(SmsTemplateDO::class)]
    public function getSmsTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getSmsTemplate($id)?->toRespVO());
    }

    /**
     * SmsTemplatePageReqVO（@Valid）：type、status、code、content、apiTemplateId、channelId、createTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'code', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'content', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'apiTemplateId', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'channelId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(SmsTemplateDO::class, page: true)]
    public function getSmsTemplatePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $filter = [
            'type' => $binder->int('type'),
            'status' => $binder->int('status'),
            'code' => $binder->string('code'),
            'content' => $binder->string('content'),
            'apiTemplateId' => $binder->string('apiTemplateId'),
            'channelId' => $binder->long('channelId'),
            'createTime' => $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getSmsTemplatePage($page, $filter);

        return Responses::success(PageResult::of($total, $rows, static fn(SmsTemplateDO $template): array => $template->toRespVO()));
    }

    /**
     * 只含开启的模板，按编号升序，只要求登录。
     */
    #[ResponseVO(SmsTemplateDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleSmsTemplateList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(SmsTemplateDO $template): array => $template->toSimpleRespVO(),
            $this->service->getSmsTemplateListByStatus(CommonStatus::ENABLE),
        ));
    }

    /**
     * SmsTemplateController#sendSms：按管理员发送，userId 为 null。
     */
    #[RequestVO(SmsTemplateSendReqVO::class)]
    #[ResponseVO('int')]
    public function sendSms(HttpRequest $request): Response
    {
        $req = SmsTemplateSendReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->sender->sendSingleSmsToAdmin(WebSecurity::operator($request), $req->mobile, $req->templateCode, $req->templateParams));
    }

    /**
     * 短信模板.xls，工作表「数据」；SmsTemplatePageReqVO（@Valid），pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'code', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'content', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'apiTemplateId', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'channelId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportSmsTemplateExcel(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $filter = [
            'type' => $binder->int('type'),
            'status' => $binder->int('status'),
            'code' => $binder->string('code'),
            'content' => $binder->string('content'),
            'apiTemplateId' => $binder->string('apiTemplateId'),
            'channelId' => $binder->long('channelId'),
            'createTime' => $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [, $rows] = $this->service->getSmsTemplatePage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $filter);
        $sheet = new Sheet('数据', ['编号', '短信签名', '开启状态', '模板编码', '模板名称', '模板内容', '备注', '短信 API 的模板编号', '短信渠道编号', '短信渠道编码', '创建时间']);
        foreach ($rows as $template) {
            $sheet->add(
                Cell::long($template->id),
                DictConvert::cell($this->dicts, DictTypes::SMS_TEMPLATE_TYPE, $template->type),
                DictConvert::cell($this->dicts, DictTypes::COMMON_STATUS, $template->status),
                Cell::text($template->code),
                Cell::text($template->name),
                Cell::text($template->content),
                Cell::text($template->remark),
                Cell::text($template->apiTemplateId),
                Cell::long($template->channelId),
                DictConvert::cell($this->dicts, DictTypes::SMS_CHANNEL_CODE, $template->channelCode),
                Cell::dateTime($template->createTime),
            );
        }

        return ExcelResponses::write('短信模板.xls', $sheet);
    }
}
