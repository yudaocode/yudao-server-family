<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelReader;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Row;
use app\framework\excel\Sheet;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class UserImportController
{
    public function __construct(
        private readonly UserImportService $service,
        private readonly DictLookup $dictLookup,
    ) {}

    /**
     * UserController#importTemplate：两行示例数据，性别、状态按字典标签输出。
     */
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function importTemplate(HttpRequest $request): Response
    {
        $sheet = new Sheet('用户列表', UserImportExcelVO::HEADERS);
        $samples = [
            new UserImportExcelVO('yunai', '芋道', 1, 'yunai@iocoder.cn', '15601691300', 1, 0),
            new UserImportExcelVO('yuanma', '源码', 2, 'yuanma@iocoder.cn', '15601701300', 2, 1),
        ];
        foreach ($samples as $row) {
            $sheet->add(
                Cell::text($row->username),
                Cell::text($row->nickname),
                Cell::long($row->deptId),
                Cell::text($row->email),
                Cell::text($row->mobile),
                DictConvert::cell($this->dictLookup, DictTypes::USER_SEX, $row->sex),
                DictConvert::cell($this->dictLookup, DictTypes::COMMON_STATUS, $row->status),
            );
        }

        return ExcelResponses::write('用户导入模板.xls', $sheet);
    }

    /**
     * UserController#importExcel：file 必填，updateSupport 缺省为 false。缺少文件部件时 Java 抛
     * MissingServletRequestPartException，没有对应的处理器，按系统异常。
     */
    #[OA\Parameter(name: 'updateSupport', in: 'query', required: false, schema: new OA\Schema(type: 'boolean'))]
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'multipart/form-data', schema: new OA\Schema(required: ['file'], properties: [
        new OA\Property(property: 'file', type: 'string', format: 'binary'),
        new OA\Property(property: 'updateSupport', type: 'boolean'),
    ], type: 'object')))]
    #[ResponseVO('array{createUsernames: list<string>, updateUsernames: list<string>, failureUsernames: array<string, string>}')]
    public function importExcel(HttpRequest $request): Response
    {
        $form = $request->multipartForm();
        $file = $form?->file('file') ?? throw new \RuntimeException('缺少文件部件 file');
        $updateSupport = $request->parameters()->optionalBool('updateSupport', $form) ?? false;
        $tenant = WebSecurity::tenantScope($request);
        $data = WebSecurity::dataPermission($request);
        $rows = array_map(
            fn(Row $row): UserImportExcelVO => UserImportExcelVO::fromRow($row, $this->dictLookup),
            ExcelReader::read($file->content),
        );
        $resp = $this->service->importUserList(WebSecurity::operator($request), $tenant, $data, $rows, $updateSupport);

        return Responses::success($resp->toJson());
    }
}
