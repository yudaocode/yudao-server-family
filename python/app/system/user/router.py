"""管理后台 - 用户、用户个人中心，对应 Java UserController、UserProfileController。导出、导入 Excel 不在本阶段。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.util.text import is_blank, trim_control
from app.framework.security import LoginUser
from app.framework.web.params import QueryBinder, optional_long, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import (
    AUTHENTICATED,
    data_scope,
    login_user,
    operate_request,
    operator,
    require_permission,
    tenant_scope,
)
from app.system.dept.schemas import DeptSimpleRespVO
from app.system.dict.service import DictService
from app.system.error_code import DICT_TYPE_COMMON_STATUS, STATUS_ENABLE
from app.system.permission.schemas import RoleSimpleRespVO
from app.system.post.schemas import PostSimpleRespVO
from app.system.user.admin import UserAdminService
from app.system.user.schemas import (
    UserProfileRespVO,
    UserProfileUpdatePasswordReqVO,
    UserProfileUpdateReqVO,
    UserRespVO,
    UserSaveReqVO,
    UserSimpleRespVO,
    UserUpdatePasswordReqVO,
    UserUpdateStatusReqVO,
)


def _current_user(request: Request) -> LoginUser:
    user = login_user(request)
    if user is None:
        raise RuntimeError("个人中心需要登录用户")
    return user


def register(routes: RouteGroup, service: UserAdminService, dicts: DictService) -> None:
    _register_users(routes, service, dicts)
    _register_profile(routes, service)


def _register_users(routes: RouteGroup, service: UserAdminService, dicts: DictService) -> None:
    @routes.route("POST", "/system/user/create", require_permission("system:user:create"), summary="新增用户")
    async def create_user(request: Request) -> Response:
        req = await bind_json(request, UserSaveReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        return success(await service.create_user(scope, data, operate_request(request), req))

    @routes.route("PUT", "/system/user/update", require_permission("system:user:update"), summary="修改用户")
    async def update_user(request: Request) -> Response:
        req = await bind_json(request, UserSaveReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user(scope, data, operate_request(request), req)
        return success(True)

    @routes.route("DELETE", "/system/user/delete", require_permission("system:user:delete"), summary="删除用户")
    async def delete_user(request: Request) -> Response:
        user_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.delete_user(scope, data, operate_request(request), user_id)
        return success(True)

    @routes.route(
        "DELETE", "/system/user/delete-list", require_permission("system:user:delete"), summary="批量删除用户"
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
    )
    async def update_user_password(request: Request) -> Response:
        req = await bind_json(request, UserUpdatePasswordReqVO)
        assert req.id is not None and req.password is not None
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_password(scope, data, operate_request(request), req.id, req.password)
        return success(True)

    @routes.route("PUT", "/system/user/update-status", require_permission("system:user:update"), summary="修改用户状态")
    async def update_user_status(request: Request) -> Response:
        req = await bind_json(request, UserUpdateStatusReqVO)
        # @InDict(type = common_status) 在 Bean Validation 阶段查字典（权限判定之前）
        await dicts.validate_in_dict(DICT_TYPE_COMMON_STATUS, req.status)
        assert req.id is not None and req.status is not None
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_status(scope, data, operator(request), req.id, req.status)
        return success(True)

    @routes.route("GET", "/system/user/page", require_permission("system:user:query"), summary="获得用户分页列表")
    async def get_user_page(request: Request) -> Response:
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
            page,
            username=username,
            mobile=mobile,
            status=status,
            create_time=create_time,
            dept_id=dept_id,
            role_id=role_id,
        )
        if not result.items:
            return success({"list": [], "total": result.total})
        depts = await service.dept_map(scope, data, result.items)
        return success(result.map(lambda row: UserRespVO.of(row, depts)).to_wire())

    @routes.route("GET", "/system/user/list", require_permission("system:user:query"), summary="获得用户列表")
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

    @routes.route("GET", "/system/user/list-all-simple", AUTHENTICATED, summary="获取用户精简信息列表")
    async def get_simple_user_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route("GET", "/system/user/simple-list", AUTHENTICATED, summary="获取用户精简信息列表")
    async def get_simple_user_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route("GET", "/system/user/get", require_permission("system:user:query"), summary="获得用户详情")
    async def get_user(request: Request) -> Response:
        user_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        row = await service.get_user(scope, data, user_id)
        if row is None:
            return success(None)
        depts = await service.dept_map(scope, data, [row])
        return success(UserRespVO.of(row, depts))

    @routes.route("GET", "/system/user/get-simple", AUTHENTICATED, summary="获得用户精简信息")
    async def get_simple_user(request: Request) -> Response:
        user_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        row = await service.get_user(scope, data, user_id)
        if row is None:
            return success(None)
        depts = await service.dept_map(scope, data, [row])
        return success(UserSimpleRespVO.of(row, depts))

    @routes.route("GET", "/system/user/list-by-nickname", AUTHENTICATED, summary="按昵称模糊搜索用户精简信息")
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
    @routes.route("GET", "/system/user/profile/get", AUTHENTICATED, summary="获得登录用户信息")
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

    @routes.route("PUT", "/system/user/profile/update", AUTHENTICATED, summary="修改用户个人信息")
    async def update_user_profile(request: Request) -> Response:
        req = await bind_json(request, UserProfileUpdateReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_profile(scope, data, _current_user(request).id, req)
        return success(True)

    @routes.route("PUT", "/system/user/profile/update-password", AUTHENTICATED, summary="修改用户个人密码")
    async def update_user_profile_password(request: Request) -> Response:
        req = await bind_json(request, UserProfileUpdatePasswordReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_user_profile_password(scope, data, _current_user(request).id, req)
        return success(True)
