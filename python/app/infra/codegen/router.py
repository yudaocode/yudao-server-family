"""管理后台 - 代码生成器，对应 Java CodegenController（规则同 Go 参照 `internal/infra/codegen/handler.go`）。"""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import datetime, tzinfo

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.exception import invalid_param
from app.framework.common.pojo import PageResult
from app.framework.security import require_permission
from app.framework.web.body import FieldType, RawMember, array_elements, decode_nested_object, iter_object
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, ReqModel, bind_json, field_types, read_json_body
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, login_user, operator
from app.framework.web.validation import validate
from app.infra.codegen.engine import GenFile
from app.infra.codegen.schemas import (
    CodegenColumnRespVO,
    CodegenColumnSaveReqVO,
    CodegenCreateListReqVO,
    CodegenDetailRespVO,
    CodegenPreviewRespVO,
    CodegenTableRespVO,
    CodegenTableSaveReqVO,
    DatabaseTableRespVO,
)
from app.infra.codegen.service import CodegenService
from app.infra.file.attachment import content_disposition

_PREFIX = "/infra/codegen"


class CodegenUpdateReqVO(ReqModel):
    table: CodegenTableSaveReqVO
    columns: list[CodegenColumnSaveReqVO | None]


_UPDATE_FIELDS = {"table": FieldType.RAW, "columns": FieldType.RAW}


async def bind_update(request: Request) -> tuple[CodegenTableSaveReqVO, list[CodegenColumnSaveReqVO | None]]:
    """CodegenUpdateReqVO：按 Jackson 流式读取请求体，顶层 table、columns 按文档顺序逐次出现立即转换（嵌套对象逐层按
    同样的规则转换，类型错误带完整路径）：重复出现时前一次的类型错误先报出，后一次覆盖前一次（后一次为 null 时重置为
    null）。再按 @Valid 校验：table、columns 非 null，table 的各字段与 @AssertTrue，columns 每个非 null 成员的各字段
    （多个违规时 Java 不保证取哪一条，这里按 table、columns 的顺序取第一条）。columns 的 null 成员原样保留，交给权限、
    表存在性校验之后的 service（Java 在 updateCodegen 里才处理到 null 成员）。"""
    zone: tzinfo = request.app.state.time_zone
    table: CodegenTableSaveReqVO | None = None
    columns: list[CodegenColumnSaveReqVO | None] | None = None
    for name, member in iter_object(await read_json_body(request), _UPDATE_FIELDS, zone):
        if name == "table":
            table = None if member.value is None else _bind_table(member, zone)
        else:
            columns = None if member.value is None else _bind_columns(member, zone)
    if table is None:
        raise invalid_param("表定义不能为空")
    if columns is None:
        raise invalid_param("字段定义不能为空")
    validate(table)
    for column in columns:
        if column is not None:  # @Valid 跳过 null 成员
            validate(column)
    return table, columns


def _bind_table(member: RawMember, zone: tzinfo) -> CodegenTableSaveReqVO:
    values = decode_nested_object(member, field_types(CodegenTableSaveReqVO), zone, "table")
    return CodegenTableSaveReqVO.model_validate(values)


def _bind_columns(member: RawMember, zone: tzinfo) -> list[CodegenColumnSaveReqVO | None]:
    columns: list[CodegenColumnSaveReqVO | None] = []
    for index, element in enumerate(array_elements(member, "columns")):
        if element.value is None:
            columns.append(None)
            continue
        values = decode_nested_object(element, field_types(CodegenColumnSaveReqVO), zone, f"columns[{index}]")
        columns.append(CodegenColumnSaveReqVO.model_validate(values))
    return columns


def register(routes: RouteGroup, service: CodegenService) -> None:
    @routes.route(
        "GET",
        _PREFIX + "/db/table/list",
        require_permission("infra:codegen:query"),
        summary="获得数据库自带的表定义列表",
        query={"dataSourceConfigId": int, "name": str | None, "comment": str | None},
        result=list[DatabaseTableRespVO],
    )
    async def get_database_table_list(request: Request) -> Response:
        params = await Params.of(request)
        data_source_config_id = required_long(params, "dataSourceConfigId")
        await authorize(request)
        tables = await service.get_database_table_list(
            data_source_config_id, params.string("name"), params.string("comment")
        )
        return success([DatabaseTableRespVO(name=table.name, comment=table.comment) for table in tables])

    @routes.route(
        "GET",
        _PREFIX + "/table/list",
        require_permission("infra:codegen:query"),
        summary="获得表定义列表",
        query={"dataSourceConfigId": int},
        result=list[CodegenTableRespVO],
    )
    async def get_codegen_table_list(request: Request) -> Response:
        data_source_config_id = required_long(await Params.of(request), "dataSourceConfigId")
        await authorize(request)
        rows = await service.get_codegen_table_list(data_source_config_id)
        return success([CodegenTableRespVO.of(row) for row in rows])

    @routes.route(
        "GET",
        _PREFIX + "/table/page",
        require_permission("infra:codegen:query"),
        summary="获得表定义分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "tableName": str | None,
            "tableComment": str | None,
            "className": str | None,
            "createTime": list[str] | None,
        },
        result=PageResult[CodegenTableRespVO],
    )
    async def get_codegen_table_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        table_name, table_comment = binder.string("tableName"), binder.string("tableComment")
        class_name, create_time = binder.string("className"), binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_codegen_table_page(page, table_name, table_comment, class_name, create_time)
        return success(result.map(CodegenTableRespVO.of).to_wire())

    @routes.route(
        "GET",
        _PREFIX + "/detail",
        require_permission("infra:codegen:query"),
        summary="获得表和字段的明细",
        query={"tableId": int},
        result=CodegenDetailRespVO,
    )
    async def get_codegen_detail(request: Request) -> Response:
        table_id = required_long(await Params.of(request), "tableId")
        await authorize(request)
        table, columns = await service.get_codegen_detail(table_id)
        return success(
            CodegenDetailRespVO(
                table=None if table is None else CodegenTableRespVO.of(table),
                columns=[CodegenColumnRespVO.of(column) for column in columns],
            )
        )

    @routes.route(
        "POST",
        _PREFIX + "/create-list",
        require_permission("infra:codegen:create"),
        summary="基于数据库的表结构，创建代码生成器的表和字段定义",
        body=CodegenCreateListReqVO,
        result=list[int],
    )
    async def create_codegen_list(request: Request) -> Response:
        req = await bind_json(request, CodegenCreateListReqVO)
        await authorize(request)
        assert req.data_source_config_id is not None and req.table_names is not None
        # SecurityFrameworkUtils#getLoginUserNickname：登录用户 info 里的 nickname，没有时为 null
        user = login_user(request)
        author = None if user is None else user.info.get("nickname")
        ids = await service.create_codegen_list(operator(request), author, req.data_source_config_id, req.table_names)
        return success(ids)

    @routes.route(
        "PUT",
        _PREFIX + "/update",
        require_permission("infra:codegen:update"),
        summary="更新数据库的表和字段定义",
        body=CodegenUpdateReqVO,
        result=bool,
    )
    async def update_codegen(request: Request) -> Response:
        table, columns = await bind_update(request)
        await authorize(request)
        await service.update_codegen(operator(request), table, columns)
        return success(True)

    @routes.route(
        "PUT",
        _PREFIX + "/sync-from-db",
        require_permission("infra:codegen:update"),
        summary="基于数据库的表结构，同步数据库的表和字段定义",
        query={"tableId": int},
        result=bool,
    )
    async def sync_codegen_from_db(request: Request) -> Response:
        table_id = required_long(await Params.of(request), "tableId")
        await authorize(request)
        await service.sync_codegen_from_db(operator(request), table_id)
        return success(True)

    @routes.route(
        "DELETE",
        _PREFIX + "/delete",
        require_permission("infra:codegen:delete"),
        summary="删除数据库的表和字段定义",
        query={"tableId": int},
        result=bool,
    )
    async def delete_codegen(request: Request) -> Response:
        table_id = required_long(await Params.of(request), "tableId")
        await authorize(request)
        await service.delete_codegen(operator(request), table_id)
        return success(True)

    @routes.route(
        "DELETE",
        _PREFIX + "/delete-list",
        require_permission("infra:codegen:delete"),
        summary="批量删除数据库的表和字段定义",
        query={"tableIds": list[int]},
        result=bool,
    )
    async def delete_codegen_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "tableIds")
        await authorize(request)
        await service.delete_codegen_list(operator(request), ids)
        return success(True)

    @routes.route(
        "GET",
        _PREFIX + "/preview",
        require_permission("infra:codegen:preview"),
        summary="预览生成代码",
        query={"tableId": int},
        result=list[CodegenPreviewRespVO],
    )
    async def preview_codegen(request: Request) -> Response:
        table_id = required_long(await Params.of(request), "tableId")
        await authorize(request)
        files = await service.generation_codes(table_id)
        return success([CodegenPreviewRespVO(file_path=file.path, code=file.code) for file in files])

    @routes.route(
        "GET",
        _PREFIX + "/download",
        require_permission("infra:codegen:download"),
        summary="下载生成代码",
        query={"tableId": int},
    )
    async def download_codegen(request: Request) -> Response:
        """CodegenController#downloadCodegen：hutool ZipUtil.zip 按生成顺序写入各文件（DEFLATED，不写目录项），经
        FileTypeUtils#writeAttachment 以附件输出 codegen.zip。"""
        table_id = required_long(await Params.of(request), "tableId")
        await authorize(request)
        files = await service.generation_codes(table_id)
        modified = datetime.now(request.app.state.time_zone)
        content = await asyncio.to_thread(zip_files, files, modified)
        headers = {
            "Content-Type": "application/zip;charset=UTF-8",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": content_disposition("attachment", "codegen.zip"),
        }
        return Response(content, media_type="application/zip", headers=headers)


def zip_files(files: list[GenFile], modified: datetime) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for file in files:
            entry = zipfile.ZipInfo(file.path, date_time=modified.timetuple()[:6])
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, file.code.encode("utf-8"))
    return buffer.getvalue()
