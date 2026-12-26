<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\common\exception\ServiceException;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\Params;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\HttpUtils;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use Psr\Log\LoggerInterface;
use think\Response;

final class FileController
{
    public function __construct(
        private readonly FileService $service,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * FileUploadReqVO 按表单绑定：file 必填（第一个取得到文件名的 file 部件，传成文本时是类型错误），directory 须是合法目录，
     * 传成文件时是类型错误。
     */
    #[OA\Parameter(name: 'directory', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'multipart/form-data', schema: new OA\Schema(required: ['file'], properties: [
        new OA\Property(property: 'file', type: 'string', format: 'binary'),
        new OA\Property(property: 'directory', type: 'string'),
    ], type: 'object')))]
    #[ResponseVO('string')]
    public function uploadFile(HttpRequest $request): Response
    {
        $form = $request->multipartForm();
        $binder = QueryBinder::of($request, $this->config->zone());
        $directory = $binder->formString('directory', $form);
        $file = $binder->file('file', $form);
        $binder->check();
        if ($file === null) {
            throw ServiceException::invalidParam('文件附件不能为空');
        }
        if (!FilePathUtils::isDirectoryValid($directory)) {
            throw ServiceException::invalidParam('文件目录不正确');
        }
        $url = $this->service->createFile(WebSecurity::operator($request), $file->filename, $file->content, $directory);

        return Responses::success($url);
    }

    #[OA\Parameter(name: 'name', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'directory', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('array{configId: int, uploadUrl: string, url: string, path: string}')]
    public function getFilePresignedUrl(HttpRequest $request): Response
    {
        $params = $request->parameters();
        $name = $params->requiredString('name');

        return Responses::success($this->service->presignPutUrl($name, $params->optionalString('directory')));
    }

    #[RequestVO(FileCreateReqVO::class)]
    #[ResponseVO('int')]
    public function createFile(HttpRequest $request): Response
    {
        $req = FileCreateReqVO::fromJson($request->jsonBody());

        return Responses::success($this->service->createFileRecord(WebSecurity::operator($request), $req));
    }

    /**
     * FileController#getFileContent：路径取原始请求 URI 里第一个 `/get/` 之后的部分，按 HttpUtils#decodeUrlPath 解码
     * （`+` 保持字面）。路径为空或解码失败按系统异常；路径不合法返回「文件路径不正确」；文件不存在返回 HTTP 404、空响应体；
     * 否则按 FileTypeUtils#writeAttachment 输出。
     */
    #[OA\Parameter(name: 'configId', in: 'path', required: true, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'path', in: 'path', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(mediaType: 'application/octet-stream')]
    public function getFileContent(HttpRequest $request, string $configId): Response
    {
        $id = Params::parse('configId=' . rawurlencode($configId))->requiredLong('configId');
        $uri = (string) $request->server('REQUEST_URI');
        $query = strpos($uri, '?');
        $uri = $query === false ? $uri : substr($uri, 0, $query);
        $get = strpos($uri, '/get/');
        $rawPath = $get === false ? '' : substr($uri, $get + 5);
        if ($rawPath === '') {
            throw new \RuntimeException('结尾的 path 路径必须传递');
        }
        $path = HttpUtils::decodeUrlPath($rawPath);
        $file = $this->service->getFileContent($id, $path);
        if ($file === null) {
            $this->logger->warning('文件不存在', ['configId' => $id, 'path' => $path]);

            return Response::create('', 'html', 404)->header(['Content-Type' => '']);
        }

        return FileTypeUtils::attachment($file[0], $file[1]);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(FileDO::class)]
    public function getFile(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getFile($id)->toRespVO());
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteFile(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteFile(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteFileList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteFileList(WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    /**
     * FilePageReqVO（@Valid）：path、type、createTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'path', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(FileDO::class, page: true)]
    public function getFilePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $path = $binder->string('path');
        $type = $binder->string('type');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getFilePage($page, $path, $type, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(FileDO $file): array => $file->toRespVO()));
    }
}
