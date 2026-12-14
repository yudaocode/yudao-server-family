"""管理后台 - 代码生成器，对应 Java CodegenController（规则同 Go 参照 `internal/infra/codegen/handler.go`）。"""

from __future__ import annotations

from datetime import tzinfo

from starlette.requests import Request
from starlette.responses import Response

from app.framework.exception import invalid_param
from app.framework.web.body import FieldType, array_elements, decode_nested_object, decode_object
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json, field_types, read_json_body
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, login_user, operator, require_permission
from app.framework.web.validation import validate
from app.infra.codegen.schemas import (
    CodegenColumnRespVO,
    CodegenColumnSaveReqVO,
    CodegenCreateListReqVO,
    CodegenDetailRespVO,
    CodegenTableRespVO,
    CodegenTableSaveReqVO,
    DatabaseTableRespVO,
)
from app.infra.codegen.service import CodegenService

_PREFIX = "/infra/codegen"
_UPDATE_FIELDS = {"table": FieldType.RAW, "columns": FieldType.RAW}


class NullColumnError(RuntimeError):
    """字段定义含 null 成员：BeanUtils.toBean 后 updateById(null) 抛异常（系统异常）。"""


async def bind_update(request: Request) -> tuple[CodegenTableSaveReqVO, list[CodegenColumnSaveReqVO]]:
    """CodegenUpdateReqVO：先按 Jackson 读完整个请求体（嵌套对象按文档顺序逐层按同样的规则转换，类型错误带完整
    路径），再按 @Valid 校验：table、columns 非 null，table 的各字段与 @AssertTrue，columns 每个非 null 成员的各字段
    （多个违规时 Java 不保证取哪一条，这里按 table、columns 的顺序取第一条）。"""
    zone: tzinfo = request.app.state.time_zone
    members = decode_object(await read_json_body(request), _UPDATE_FIELDS, zone)
    table: CodegenTableSaveReqVO | None = None
    columns: list[CodegenColumnSaveReqVO | None] | None = None
    for name, member in members.items():
        if member.value is None:
            continue
        if name == "table":
            values = decode_nested_object(member, field_types(CodegenTableSaveReqVO), zone, "table")
            table = CodegenTableSaveReqVO.model_validate(values)
            continue
        columns = []
        for index, element in enumerate(array_elements(member, "columns")):
            if element.value is None:
                columns.append(None)
                continue
            path = f"columns[{index}]"
            values = decode_nested_object(element, field_types(CodegenColumnSaveReqVO), zone, path)
            columns.append(CodegenColumnSaveReqVO.model_validate(values))
    if table is None:
        raise invalid_param("表定义不能为空")
    if columns is None:
        raise invalid_param("字段定义不能为空")
    validate(table)
    for column in columns:
        if column is not None:  # @Valid 跳过 null 成员
            validate(column)
    checked = [column for column in columns if column is not None]
    if len(checked) != len(columns):
        raise NullColumnError("字段定义含 null 成员")
    return table, checked


def register(routes: RouteGroup, service: CodegenService) -> None:
    @routes.route(
        "GET",
        _PREFIX + "/db/table/list",
        require_permission("infra:codegen:query"),
        summary="获得数据库自带的表定义列表",
    )
    async def get_database_table_list(request: Request) -> Response:
        params = await Params.of(request)
        data_source_config_id = required_long(params, "dataSourceConfigId")
        await authorize(request)
        tables = await service.get_database_table_list(
            data_source_config_id, params.string("name"), params.string("comment")
        )
        return success([DatabaseTableRespVO(name=table.name, comment=table.comment) for table in tables])

    @routes.route("GET", _PREFIX + "/table/list", require_permission("infra:codegen:query"), summary="获得表定义列表")
    async def get_codegen_table_list(request: Request) -> Response:
        data_source_config_id = required_long(await Params.of(request), "dataSourceConfigId")
        await authorize(request)
        rows = await service.get_codegen_table_list(data_source_config_id)
        return success([CodegenTableRespVO.of(row) for row in rows])

    @routes.route("GET", _PREFIX + "/table/page", require_permission("infra:codegen:query"), summary="获得表定义分页")
    async def get_codegen_table_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        table_name, table_comment = binder.string("tableName"), binder.string("tableComment")
        class_name, create_time = binder.string("className"), binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_codegen_table_page(page, table_name, table_comment, class_name, create_time)
        return success(result.map(CodegenTableRespVO.of).to_wire())

    @routes.route("GET", _PREFIX + "/detail", require_permission("infra:codegen:query"), summary="获得表和字段的明细")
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
        "PUT", _PREFIX + "/update", require_permission("infra:codegen:update"), summary="更新数据库的表和字段定义"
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
    )
    async def sync_codegen_from_db(request: Request) -> Response:
        table_id = required_long(await Params.of(request), "tableId")
        await authorize(request)
        await service.sync_codegen_from_db(operator(request), table_id)
        return success(True)

    @routes.route(
        "DELETE", _PREFIX + "/delete", require_permission("infra:codegen:delete"), summary="删除数据库的表和字段定义"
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
    )
    async def delete_codegen_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "tableIds")
        await authorize(request)
        await service.delete_codegen_list(operator(request), ids)
        return success(True)
