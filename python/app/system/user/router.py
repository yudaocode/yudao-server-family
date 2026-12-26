"""管理后台 - 用户、用户个人中心，对应 Java UserController、UserProfileController。导出、导入 Excel 不在本阶段。"""

from __future__ import annotations

import asyncio

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_DISABLE, STATUS_ENABLE
from app.framework.common.pojo import PageResult
from app.framework.common.util.text import is_blank, trim_control
from app.framework.dict import Dicts
from app.framework.excel import Sheet, date_time, dict_cell, dict_int, export_page, long, text, write
from app.framework.excel import read as excel_read
from app.framework.security import AUTHENTICATED, LoginUser, require_permission
from app.framework.web.multipart import MULTIPART_FILE_TYPE, MissingPartError, UploadedFile, multipart_form
from app.framework.web.params import (
    QueryBinder,
    optional_bool,
    optional_long,
    param_mismatch,
    required_long,
    required_long_list,
)
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, data_scope, login_user, operate_request, operator, tenant_scope
from app.system.dept.schemas import DeptSimpleRespVO
from app.system.dict.service import DictService
from app.system.enums import DICT_TYPE_COMMON_STATUS, DICT_TYPE_USER_SEX, SEX_FEMALE, SEX_MALE
from app.system.permission.schemas import RoleSimpleRespVO
from app.system.post.schemas import PostSimpleRespVO
from app.system.user.admin import UserAdminService
from app.system.user.schemas import (
    UserImportExcelVO,
    UserImportRespVO,
    UserProfileRespVO,
    UserProfileUpdatePasswordReqVO,
    UserProfileUpdateReqVO,
    UserRespVO,
    UserSaveReqVO,
    UserSimpleRespVO,
    UserUpdatePasswordReqVO,
    UserUpdateStatusReqVO,
)

# UserImportExcelVO 的 @ExcelProperty，按字段声明顺序；导入模板用同一表头
IMPORT_HEADERS = ("登录名称", "用户名称", "部门编号", "用户邮箱", "手机号码", "用户性别", "账号状态")


def _read_upload(uploaded: UploadedFile) -> bytes:
    with uploaded.open() as handle:
        return handle.read()


async def read_import_rows(dicts: Dicts, content: bytes) -> list[UserImportExcelVO]:
    """ExcelUtils.read(file, UserImportExcelVO.class)：性别、状态按字典标签转值（只认文本单元格），部门编号不能转换为
    Long 时整体报错（按系统异常）。"""
    rows = await asyncio.to_thread(excel_read, content)
    result: list[UserImportExcelVO] = []
    for row in rows:
        dept_id = row.long(IMPORT_HEADERS[2])
        sex = await dict_int(dicts, DICT_TYPE_USER_SEX, row.text(IMPORT_HEADERS[5]))
        status = await dict_int(dicts, DICT_TYPE_COMMON_STATUS, row.text(IMPORT_HEADERS[6]))
        result.append(
            UserImportExcelVO(
                username=row.string(IMPORT_HEADERS[0]),
                nickname=row.string(IMPORT_HEADERS[1]),
                dept_id=dept_id,
                email=row.string(IMPORT_HEADERS[3]),
                mobile=row.string(IMPORT_HEADERS[4]),
                sex=sex,
                status=status,
            )
        )
    return result


def _current_user(request: Request) -> LoginUser:
    user = login_user(request)
    if user is None:
        raise RuntimeError("个人中心需要登录用户")
    return user


def register(routes: RouteGroup, service: UserAdminService, dicts: DictService) -> None:
    _register_users(routes, service, dicts)
    _register_profile(routes, service)


def _register_users(routes: RouteGroup, service: UserAdminService, dicts: DictService) -> None:
    @routes.route(
        "POST",
        "/system/user/create",
        require_permission("system:user:create"),
        summary="新增用户",
        body=UserSaveReqVO,
        result=int,
    )
    async def create_user(request: Request) -> Response:
        req = await bind_json(request, UserSaveReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        return success(await service.create_user(scope, data, operate_request(request), req))

    @routes.route(
        "PUT",
        "/system/user/update",
        require_permission("system:user:update"),
        summary="修改用户",
        body=UserSaveReqVO,
        result=bool,
    )
    async def update_user(request: Request) -> Response:
        req = await bind_json(request, UserSaveReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user(scope, data, operate_request(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/user/delete",
        require_permission("system:user:delete"),
        summary="删除用户",
        query={"id": int},
        result=bool,
    )
    async def delete_user(request: Request) -> Response:
        user_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.delete_user(scope, data, operate_request(request), user_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/user/delete-list",
        require_permission("system:user:delete"),
        summary="批量删除用户",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_user_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.delete_user_list(scope, data, operator(request), ids)
        return success(True)

    @routes.route(
        "PUT",
        "/system/user/update-password",
        require_permission("system:user:update-password"),
        summary="重置用户密码",
        body=UserUpdatePasswordReqVO,
        result=bool,
    )
    async def update_user_password(request: Request) -> Response:
        req = await bind_json(request, UserUpdatePasswordReqVO)
        assert req.id is not None and req.password is not None
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_password(scope, data, operate_request(request), req.id, req.password)
        return success(True)

    @routes.route(
        "PUT",
        "/system/user/update-status",
        require_permission("system:user:update"),
        summary="修改用户状态",
        body=UserUpdateStatusReqVO,
        result=bool,
    )
    async def update_user_status(request: Request) -> Response:
        req = await bind_json(request, UserUpdateStatusReqVO)
        # @InDict(type = common_status) 在 Bean Validation 阶段查字典（权限判定之前）
        await dicts.validate_in_dict(DICT_TYPE_COMMON_STATUS, req.status)
        assert req.id is not None and req.status is not None
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_status(scope, data, operator(request), req.id, req.status)
        return success(True)

    async def user_page(request: Request, export: bool) -> tuple[PageResult[UserRespVO], int]:
        """@Validated UserPageReqVO，再取租户与数据权限；导出时不分页。返回转换后的分页与总数。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        username, mobile, status = binder.string("username"), binder.string("mobile"), binder.int32("status")
        create_time = binder.time_range("createTime")
        dept_id, role_id = binder.int64("deptId"), binder.int64("roleId")
        binder.check()
        scope, data = await tenant_scope(request), await data_scope(request)
        result = await service.get_user_page(
            scope,
            data,
            export_page(page) if export else page,
            username=username,
            mobile=mobile,
            status=status,
            create_time=create_time,
            dept_id=dept_id,
            role_id=role_id,
        )
        depts = await service.dept_map(scope, data, result.items) if result.items else {}
        return result.map(lambda row: UserRespVO.of(row, depts)), result.total

    @routes.route(
        "GET",
        "/system/user/page",
        require_permission("system:user:query"),
        summary="获得用户分页列表",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "username": str | None,
            "mobile": str | None,
            "status": int | None,
            "deptId": int | None,
            "roleId": int | None,
        },
        result=PageResult[UserRespVO],
    )
    async def get_user_page(request: Request) -> Response:
        result, total = await user_page(request, False)
        if not result.items:
            return success({"list": [], "total": total})
        return success(result.to_wire())

    @routes.route(
        "GET",
        "/system/user/export-excel",
        require_permission("system:user:export"),
        summary="导出用户",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "username": str | None,
            "mobile": str | None,
            "status": int | None,
            "deptId": int | None,
            "roleId": int | None,
        },
    )
    async def export_user_list(request: Request) -> Response:
        """UserController#exportUserList：用户数据.xls，工作表「数据」。"""
        result, _ = await user_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet(
            "数据",
            "用户编号",
            "用户名称",
            "用户昵称",
            "部门名称",
            "用户邮箱",
            "手机号码",
            "用户性别",
            "帐号状态",
            "最后登录IP",
            "最后登录时间",
        )
        for row in result.items:
            sheet.add(
                long(row.id),
                text(row.username),
                text(row.nickname),
                text(row.dept_name),
                text(row.email),
                text(row.mobile),
                await dict_cell(lookup, DICT_TYPE_USER_SEX, row.sex),
                await dict_cell(lookup, DICT_TYPE_COMMON_STATUS, row.status),
                text(row.login_ip),
                date_time(row.login_date),
            )
        return await write("用户数据.xls", sheet)

    @routes.route("GET", "/system/user/get-import-template", AUTHENTICATED, summary="获得导入用户模板")
    async def import_template(request: Request) -> Response:
        """UserController#importTemplate：用户导入模板.xls，工作表「用户列表」，两行示例（性别、状态写字典标签）。
        Java 没有权限注解，只需登录。"""
        await authorize(request)
        lookup = Dicts(dicts)
        sheet = Sheet("用户列表", *IMPORT_HEADERS)
        for username, nickname, dept_id, email, mobile, sex, status in (
            ("yunai", "芋道", 1, "yunai@iocoder.cn", "15601691300", SEX_MALE, STATUS_ENABLE),
            ("yuanma", "源码", 2, "yuanma@iocoder.cn", "15601701300", SEX_FEMALE, STATUS_DISABLE),
        ):
            sheet.add(
                text(username),
                text(nickname),
                long(dept_id),
                text(email),
                text(mobile),
                await dict_cell(lookup, DICT_TYPE_USER_SEX, sex),
                await dict_cell(lookup, DICT_TYPE_COMMON_STATUS, status),
            )
        return await write("用户导入模板.xls", sheet)

    @routes.route(
        "POST",
        "/system/user/import",
        require_permission("system:user:import"),
        summary="导入用户",
        upload=True,
        query={"updateSupport": bool | None},
        result=UserImportRespVO,
    )
    async def import_excel(request: Request) -> Response:
        """UserController#importExcel：`@RequestParam("file") MultipartFile file`、`updateSupport`（查询串或 multipart
        文本字段，缺省 false）先绑定，再判定权限，然后读取 Excel、导入。缺少文件部件按系统异常，先于 updateSupport
        的转换与权限判定。"""
        form = multipart_form(request.scope)
        uploaded = form.file("file") if form is not None else None
        if uploaded is None:
            raise MissingPartError("file")
        update_support_type = form.file_type("updateSupport") if form is not None else None
        if update_support_type is not None:
            target = "java.lang.Boolean"
            detail = (
                f"Cannot convert value of type '{update_support_type}' to required type '{target}' "
                "for property 'updateSupport': PropertyEditor "
                "[org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value "
                f"of type '{update_support_type}'"
                if update_support_type == MULTIPART_FILE_TYPE
                else f"Failed to convert from type [{update_support_type}<?>] to type "
                f"[@org.springframework.web.bind.annotation.RequestParam {target}] for value [[...]]"
            )
            raise param_mismatch("updateSupport", update_support_type, target, detail)
        update_support = optional_bool(await Params.of(request), "updateSupport")
        scope, data = await tenant_scope(request), await data_scope(request)
        content = await asyncio.to_thread(_read_upload, uploaded)
        rows = await read_import_rows(Dicts(dicts), content)
        resp = await service.import_user_list(scope, data, operator(request), rows, bool(update_support))
        return success(resp)

    @routes.route(
        "GET",
        "/system/user/list",
        require_permission("system:user:query"),
        summary="获得用户列表",
        query={"ids": list[int]},
        result=list[UserRespVO],
    )
    async def get_user_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope, data = await tenant_scope(request), await data_scope(request)
        # null 成员按 IN (NULL) 匹配不到行
        rows = await service.get_user_list(scope, data, ids.values)
        if not rows:
            return success([])
        depts = await service.dept_map(scope, data, rows)
        return success([UserRespVO.of(row, depts) for row in rows])

    async def simple_list(request: Request) -> Response:
        dept_id = optional_long(await Params.of(request), "deptId")
        scope, data = await tenant_scope(request), await data_scope(request)
        rows = await service.get_user_list_by_status(scope, data, STATUS_ENABLE, dept_id)
        depts = await service.dept_map(scope, data, rows)
        return success([UserSimpleRespVO.of(row, depts) for row in rows])

    @routes.route(
        "GET",
        "/system/user/list-all-simple",
        AUTHENTICATED,
        summary="获取用户精简信息列表",
        query={"deptId": int | None},
        result=list[UserSimpleRespVO],
    )
    async def get_simple_user_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET",
        "/system/user/simple-list",
        AUTHENTICATED,
        summary="获取用户精简信息列表",
        query={"deptId": int | None},
        result=list[UserSimpleRespVO],
    )
    async def get_simple_user_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET",
        "/system/user/get",
        require_permission("system:user:query"),
        summary="获得用户详情",
        query={"id": int},
        result=UserRespVO,
    )
    async def get_user(request: Request) -> Response:
        user_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        row = await service.get_user(scope, data, user_id)
        if row is None:
            return success(None)
        depts = await service.dept_map(scope, data, [row])
        return success(UserRespVO.of(row, depts))

    @routes.route(
        "GET",
        "/system/user/get-simple",
        AUTHENTICATED,
        summary="获得用户精简信息",
        query={"id": int},
        result=UserSimpleRespVO,
    )
    async def get_simple_user(request: Request) -> Response:
        user_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        row = await service.get_user(scope, data, user_id)
        if row is None:
            return success(None)
        depts = await service.dept_map(scope, data, [row])
        return success(UserSimpleRespVO.of(row, depts))

    @routes.route(
        "GET",
        "/system/user/list-by-nickname",
        AUTHENTICATED,
        summary="按昵称模糊搜索用户精简信息",
        query={"nickname": str},
        result=list[UserSimpleRespVO],
    )
    async def get_simple_user_list_by_nickname(request: Request) -> Response:
        """昵称为空白（StrUtil.isBlank）时返回空列表，否则去掉首尾空白（String#trim）后模糊匹配。"""
        nickname = (await Params.of(request)).required_string("nickname")
        scope, data = await tenant_scope(request), await data_scope(request)
        if is_blank(nickname):
            return success([])
        rows = await service.get_user_list_by_nickname(scope, data, trim_control(nickname))
        depts = await service.dept_map(scope, data, rows)
        return success([UserSimpleRespVO.of(row, depts) for row in rows])


def _register_profile(routes: RouteGroup, service: UserAdminService) -> None:
    @routes.route(
        "GET", "/system/user/profile/get", AUTHENTICATED, summary="获得登录用户信息", result=UserProfileRespVO
    )
    async def get_user_profile(request: Request) -> Response:
        scope = await tenant_scope(request)
        user, roles, dept, posts = await service.get_user_profile(scope, _current_user(request).id)
        return success(
            UserProfileRespVO(
                id=user["id"],
                username=user["username"],
                nickname=user["nickname"],
                email=user["email"],
                mobile=user["mobile"],
                sex=user["sex"],
                avatar=user["avatar"],
                login_ip=user["login_ip"],
                login_date=user["login_date"],
                create_time=user["create_time"],
                roles=[RoleSimpleRespVO.of(row) for row in roles],
                dept=DeptSimpleRespVO.of(dept) if dept is not None else None,
                posts=None if posts is None else [PostSimpleRespVO.of(row) for row in posts],
            )
        )

    @routes.route(
        "PUT",
        "/system/user/profile/update",
        AUTHENTICATED,
        summary="修改用户个人信息",
        body=UserProfileUpdateReqVO,
        result=bool,
    )
    async def update_user_profile(request: Request) -> Response:
        req = await bind_json(request, UserProfileUpdateReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_profile(scope, data, _current_user(request).id, req)
        return success(True)

    @routes.route(
        "PUT",
        "/system/user/profile/update-password",
        AUTHENTICATED,
        summary="修改用户个人密码",
        body=UserProfileUpdatePasswordReqVO,
        result=bool,
    )
    async def update_user_profile_password(request: Request) -> Response:
        req = await bind_json(request, UserProfileUpdatePasswordReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_profile_password(scope, data, _current_user(request).id, req)
        return success(True)
