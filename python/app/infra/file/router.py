"""管理后台 - 文件配置与文件存储，对应 Java FileConfigController、FileController。

/app-api/infra/file 的三个接口（上传、预签名、登记）需要会员令牌，首版没有会员登录，不登记：匿名 401、管理员令牌按
用户类型不符 403，与 Java 的响应相同。
"""

from __future__ import annotations

import asyncio
import logging

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.exception import ServiceException, invalid_param
from app.framework.common.pojo import PageResult
from app.framework.security import AUTHENTICATED, PATH_PERMIT_ALL_TENANT_IGNORE, require_permission
from app.framework.web.multipart import MULTIPART_FILE_TYPE, multipart_form
from app.framework.web.params import QueryBinder, property_mismatch, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator
from app.infra.file.attachment import attachment_response
from app.infra.file.config_service import FileConfigService, SelectByIdsEmptyError
from app.infra.file.path import get_name, is_directory_valid
from app.infra.file.schemas import (
    FileConfigRespVO,
    FileConfigSaveReqVO,
    FileCreateReqVO,
    FilePresignedUrlRespVO,
    FileRespVO,
)
from app.infra.file.service import FileService
from app.infra.file.url import decode_url_path

logger = logging.getLogger(__name__)


class DownloadPathMissingError(ValueError):
    """下载路径为空：Java 抛 IllegalArgumentException("结尾的 path 路径必须传递")，按系统异常。"""

    def __init__(self) -> None:
        super().__init__("结尾的 path 路径必须传递")


def register_config(routes: RouteGroup, service: FileConfigService) -> None:
    @routes.route(
        "POST",
        "/infra/file-config/create",
        require_permission("infra:file-config:create"),
        body=FileConfigSaveReqVO,
        result=int,
    )
    async def create_file_config(request: Request) -> Response:
        req = await bind_json(request, FileConfigSaveReqVO)
        await authorize(request)
        return success(await service.create_file_config(operator(request), req))

    @routes.route(
        "PUT",
        "/infra/file-config/update",
        require_permission("infra:file-config:update"),
        body=FileConfigSaveReqVO,
        result=bool,
    )
    async def update_file_config(request: Request) -> Response:
        req = await bind_json(request, FileConfigSaveReqVO)
        await authorize(request)
        await service.update_file_config(operator(request), req)
        return success(True)

    @routes.route(
        "PUT",
        "/infra/file-config/update-master",
        require_permission("infra:file-config:update"),
        query={"id": int},
        result=bool,
    )
    async def update_file_config_master(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.update_file_config_master(operator(request), config_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/infra/file-config/delete",
        require_permission("infra:file-config:delete"),
        query={"id": int},
        result=bool,
    )
    async def delete_file_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_file_config(operator(request), config_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/infra/file-config/delete-list",
        require_permission("infra:file-config:delete"),
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_file_config_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        # null 成员匹配不到行
        await service.delete_file_config_list(operator(request), ids.values, ids.empty)
        return success(True)

    @routes.route(
        "GET",
        "/infra/file-config/get",
        require_permission("infra:file-config:query"),
        query={"id": int},
        result=FileConfigRespVO,
    )
    async def get_file_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_file_config(config_id)
        return success(FileConfigRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/infra/file-config/page",
        require_permission("infra:file-config:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "storage": int | None,
        },
        result=PageResult[FileConfigRespVO],
    )
    async def get_file_config_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        name, storage = binder.string("name"), binder.int32("storage")
        create_time = binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_file_config_page(page, name, storage, create_time)
        return success(result.map(FileConfigRespVO.of).to_wire())

    @routes.route(
        "GET", "/infra/file-config/test", require_permission("infra:file-config:query"), query={"id": int}, result=str
    )
    async def test_file_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        return success(await service.test_file_config(operator(request), config_id))


def _file_type_mismatch(texts: list[str]) -> ServiceException:
    """文本参数绑定到 MultipartFile 字段：没有可用的转换器，文案不含参数值；多个值的来源类型为 String[]。"""
    source = "java.lang.String" if len(texts) == 1 else "java.lang.String[]"
    target = "org.springframework.web.multipart.MultipartFile"
    detail = (
        f"Cannot convert value of type '{source}' to required type '{target}' for property 'file': "
        "no matching editors or conversion strategy found"
    )
    return property_mismatch("file", target, texts[0], source, detail)


def _multipart_string_mismatch(name: str, source: str) -> ServiceException:
    """文件部件绑定到 String 字段时的 Spring 类型错误文案。

    WebDataBinder 按字段名排序收集 multipart 转换错误。上传接口同时收到名为
    ``directory`` 的文件部件和文本 ``file`` 时，Java 先报告 directory 的错误，
    即使 file 也无法转换。先把这个错误单独构造出来，避免 Python 路由按必填
    file 的顺序提前返回。
    """
    target = "java.lang.String"
    detail = (
        f"Cannot convert value of type '{source}' to required type '{target}' for property '{name}': "
        f"no matching editors or conversion strategy found"
    )
    return property_mismatch(name, target, "", source, detail)


def register_file(routes: RouteGroup, service: FileService) -> None:
    @routes.route("POST", "/infra/file/upload", AUTHENTICATED, upload=True, query={"directory": str | None}, result=str)
    async def upload_file(request: Request) -> Response:
        """FileUploadReqVO 按表单绑定：file 必填（multipart 里名为 file 的第一个文件部件），directory 须是合法目录。

        没有文件部件而 file 是文本参数时按类型错误，先于校验；两者都有时取文件，与先后无关（同
        WebDataBinder#bindMultipart 覆盖同名参数）。"""
        params = await Params.of(request)
        directory = params.string("directory")
        form = multipart_form(request.scope)
        directory_file_type = form.file_type("directory") if form is not None else None
        if directory_file_type is not None:
            raise _multipart_string_mismatch("directory", directory_file_type)
        uploaded = form.file("file") if form is not None else None
        if uploaded is None:
            texts = params.all("file")
            if texts:
                raise _file_type_mismatch(texts)
            raise invalid_param("文件附件不能为空")
        if not is_directory_valid(directory):
            raise invalid_param("文件目录不正确")
        content = await asyncio.to_thread(uploaded.open)
        try:
            url = await service.create_file(
                operator(request), content, uploaded.size, uploaded.filename or "", directory
            )
        finally:
            await asyncio.to_thread(content.close)
        return success(url)

    @routes.route(
        "GET",
        "/infra/file/presigned-url",
        AUTHENTICATED,
        query={"name": str, "directory": str | None},
        result=FilePresignedUrlRespVO,
    )
    async def get_file_presigned_url(request: Request) -> Response:
        params = await Params.of(request)
        name = params.required_string("name")
        directory = params.string("directory")
        return success(await service.presign_put_url(name, directory))

    @routes.route("POST", "/infra/file/create", AUTHENTICATED, body=FileCreateReqVO, result=int)
    async def create_file(request: Request) -> Response:
        req = await bind_json(request, FileCreateReqVO)
        return success(await service.create_file_record(operator(request), req))

    @routes.route(
        "GET", "/infra/file/get", require_permission("infra:file:query"), query={"id": int}, result=FileRespVO
    )
    async def get_file(request: Request) -> Response:
        file_id = required_long(await Params.of(request), "id")
        await authorize(request)
        return success(FileRespVO.of(await service.get_file(file_id)))

    @routes.route(
        "DELETE", "/infra/file/delete", require_permission("infra:file:delete"), query={"id": int}, result=bool
    )
    async def delete_file(request: Request) -> Response:
        file_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_file(operator(request), file_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/infra/file/delete-list",
        require_permission("infra:file:delete"),
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_file_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        if ids.empty:
            # FileServiceImpl#deleteFileList 先 selectByIds：空集合报 SQL 语法错误（系统异常）
            raise SelectByIdsEmptyError("FileServiceImpl#deleteFileList selectByIds 空集合")
        # null 成员匹配不到行
        await service.delete_file_list(operator(request), ids.values)
        return success(True)

    async def download_file(request: Request) -> Response:
        """FileController#getFileContent：路径取原始请求 URI 里第一个 `/get/` 之后的部分，按 HttpUtils#decodeUrlPath
        解码（`+` 保持字面）。路径为空或解码失败按系统异常；路径不合法返回「文件路径不正确」；文件不存在返回 HTTP 404、
        空响应体；否则按 FileTypeUtils#writeAttachment 流式输出。"""
        config_id = required_long(Params([("configId", request.path_params["configId"])]), "configId")
        raw: bytes = request.scope.get("raw_path") or request.url.path.encode()
        request_uri = raw.decode("utf-8", "replace").partition("?")[0]
        raw_path = request_uri.partition("/get/")[2]
        if raw_path == "":
            raise DownloadPathMissingError
        path = decode_url_path(raw_path)
        content = await service.open_file(config_id, path)
        if content is None:
            logger.warning("文件不存在", extra={"configId": config_id})
            return Response(status_code=404)
        try:
            row = await service.get_file_by_config_and_path(config_id, path)
        except BaseException:
            content.close()
            raise
        filename = row["name"] if row is not None and row["name"] else get_name(path)
        return await attachment_response(filename, content, head_only=request.method == "HEAD")

    # 下载免登录、忽略租户（@PermitAll、@TenantIgnore），另由 Infra SecurityConfiguration 按路径
    # `/admin-api/infra/file/*/get/**` 放行、不限方法；`/get/**` 也匹配 `/get` 本身（路径为空，按系统异常）
    routes.route("GET", "/infra/file/{configId}/get/{path:path}", PATH_PERMIT_ALL_TENANT_IGNORE)(download_file)
    routes.route("GET", "/infra/file/{configId}/get", PATH_PERMIT_ALL_TENANT_IGNORE)(download_file)

    @routes.route(
        "GET",
        "/infra/file/page",
        require_permission("infra:file:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "path": str | None,
            "type": str | None,
        },
        result=PageResult[FileRespVO],
    )
    async def get_file_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        path, type_ = binder.string("path"), binder.string("type")
        create_time = binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_file_page(page, path, type_, create_time)
        return success(result.map(FileRespVO.of).to_wire())
