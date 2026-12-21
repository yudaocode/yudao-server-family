<?php

declare(strict_types=1);

// System 模块的显式路由：管理端 /admin-api/system/*，用户 App 的租户、字典和地区树登记在 $app（/app-api）。
// 由 route/app.php 调用；ThinkPHP 也会直接加载本文件，只得到返回的函数，不会登记。

use app\framework\web\Access;
use app\framework\web\RouteTable;
use app\system\auth\AuthController;
use app\system\auth\OAuth2TokenController;
use app\system\captcha\CaptchaController;
use app\system\dept\DeptController;
use app\system\dict\DictDataController;
use app\system\dict\DictTypeController;
use app\system\ip\AppAreaController;
use app\system\ip\AreaController;
use app\system\logger\LoginLogController;
use app\system\logger\OperateLogController;
use app\system\mail\MailAccountController;
use app\system\mail\MailLogController;
use app\system\mail\MailTemplateController;
use app\system\notice\NoticeController;
use app\system\notify\NotifyMessageController;
use app\system\notify\NotifyTemplateController;
use app\system\oauth2\OAuth2ClientController;
use app\system\permission\grant\PermissionController;
use app\system\permission\menu\MenuController;
use app\system\permission\role\RoleController;
use app\system\post\PostController;
use app\system\sms\SmsCallbackController;
use app\system\sms\SmsChannelController;
use app\system\sms\SmsLogController;
use app\system\sms\SmsTemplateController;
use app\system\social\SocialClientController;
use app\system\social\SocialUserController;
use app\system\tenant\TenantController;
use app\system\tenant\TenantPackageController;
use app\system\user\UserController;
use app\system\user\UserImportController;
use app\system\user\UserProfileController;

return static function (RouteTable $admin, RouteTable $app): void {
    // system/auth：AuthController（类上没有 @TenantIgnore）
    $admin->post('/system/auth/login', [AuthController::class, 'login'], Access::permitAll());
    $admin->post('/system/auth/logout', [AuthController::class, 'logout'], Access::permitAll());
    $admin->post('/system/auth/refresh-token', [AuthController::class, 'refreshToken'], Access::permitAll());
    $admin->get('/system/auth/get-permission-info', [AuthController::class, 'getPermissionInfo'], Access::authenticated());
    $admin->post('/system/auth/sms-login', [AuthController::class, 'smsLogin'], Access::permitAll());
    $admin->post('/system/auth/send-sms-code', [AuthController::class, 'sendLoginSmsCode'], Access::permitAll());
    $admin->post('/system/auth/reset-password', [AuthController::class, 'resetPassword'], Access::permitAll());
    $admin->post('/system/auth/register', [AuthController::class, 'register'], Access::permitAll());
    $admin->post('/system/auth/create-qrcode', [AuthController::class, 'createAuthQrcode'], Access::permitAll());
    $admin->post('/system/auth/confirm-qrcode', [AuthController::class, 'confirmAuthQrcode'], Access::authenticated());
    $admin->post('/system/auth/qrcode-login', [AuthController::class, 'qrcodeLogin'], Access::permitAll());
    $admin->get('/system/auth/social-auth-redirect', [AuthController::class, 'socialAuthRedirect'], Access::permitAll());
    $admin->post('/system/auth/social-login', [AuthController::class, 'socialLogin'], Access::permitAll());

    // system/captcha：CaptchaController（@PermitAll + @TenantIgnore）
    $admin->post('/system/captcha/get', [CaptchaController::class, 'get'], Access::permitAllTenantIgnore());
    $admin->post('/system/captcha/check', [CaptchaController::class, 'check'], Access::permitAllTenantIgnore());

    // system/tenant：登录前的三个接口（@PermitAll + @TenantIgnore）
    $admin->get('/system/tenant/get-id-by-name', [TenantController::class, 'getTenantIdByName'], Access::permitAllTenantIgnore());
    $admin->get('/system/tenant/simple-list', [TenantController::class, 'getTenantSimpleList'], Access::permitAllTenantIgnore());
    $admin->get('/system/tenant/get-by-website', [TenantController::class, 'getTenantByWebsite'], Access::permitAllTenantIgnore());
    // system/tenant：管理接口（租户表 @TenantIgnore，请求仍按普通接口校验租户）
    $admin->post('/system/tenant/create', [TenantController::class, 'createTenant'], Access::permission('system:tenant:create'));
    $admin->put('/system/tenant/update', [TenantController::class, 'updateTenant'], Access::permission('system:tenant:update'));
    $admin->delete('/system/tenant/delete', [TenantController::class, 'deleteTenant'], Access::permission('system:tenant:delete'));
    $admin->delete('/system/tenant/delete-list', [TenantController::class, 'deleteTenantList'], Access::permission('system:tenant:delete'));
    $admin->get('/system/tenant/get', [TenantController::class, 'getTenant'], Access::permission('system:tenant:query'));
    $admin->get('/system/tenant/page', [TenantController::class, 'getTenantPage'], Access::permission('system:tenant:query'));
    $admin->get('/system/tenant/export-excel', [TenantController::class, 'exportTenantExcel'], Access::permission('system:tenant:export'));

    // system/tenant-package：TenantPackageController
    $admin->post('/system/tenant-package/create', [TenantPackageController::class, 'createTenantPackage'], Access::permission('system:tenant-package:create'));
    $admin->put('/system/tenant-package/update', [TenantPackageController::class, 'updateTenantPackage'], Access::permission('system:tenant-package:update'));
    $admin->delete('/system/tenant-package/delete', [TenantPackageController::class, 'deleteTenantPackage'], Access::permission('system:tenant-package:delete'));
    $admin->delete('/system/tenant-package/delete-list', [TenantPackageController::class, 'deleteTenantPackageList'], Access::permission('system:tenant-package:delete'));
    $admin->get('/system/tenant-package/get', [TenantPackageController::class, 'getTenantPackage'], Access::permission('system:tenant-package:query'));
    $admin->get('/system/tenant-package/page', [TenantPackageController::class, 'getTenantPackagePage'], Access::permission('system:tenant-package:query'));
    $admin->get('/system/tenant-package/get-simple-list', [TenantPackageController::class, 'getTenantPackageSimpleList'], Access::authenticated());
    $admin->get('/system/tenant-package/simple-list', [TenantPackageController::class, 'getTenantPackageSimpleList'], Access::authenticated());

    // system/dept：DeptController
    $admin->post('/system/dept/create', [DeptController::class, 'createDept'], Access::permission('system:dept:create'));
    $admin->put('/system/dept/update', [DeptController::class, 'updateDept'], Access::permission('system:dept:update'));
    $admin->delete('/system/dept/delete', [DeptController::class, 'deleteDept'], Access::permission('system:dept:delete'));
    $admin->delete('/system/dept/delete-list', [DeptController::class, 'deleteDeptList'], Access::permission('system:dept:delete'));
    $admin->get('/system/dept/list', [DeptController::class, 'getDeptList'], Access::permission('system:dept:query'));
    $admin->get('/system/dept/list-all-simple', [DeptController::class, 'getSimpleDeptList'], Access::authenticated());
    $admin->get('/system/dept/simple-list', [DeptController::class, 'getSimpleDeptList'], Access::authenticated());
    $admin->get('/system/dept/get', [DeptController::class, 'getDept'], Access::permission('system:dept:query'));

    // system/post：PostController
    $admin->post('/system/post/create', [PostController::class, 'createPost'], Access::permission('system:post:create'));
    $admin->put('/system/post/update', [PostController::class, 'updatePost'], Access::permission('system:post:update'));
    $admin->delete('/system/post/delete', [PostController::class, 'deletePost'], Access::permission('system:post:delete'));
    $admin->delete('/system/post/delete-list', [PostController::class, 'deletePostList'], Access::permission('system:post:delete'));
    $admin->get('/system/post/get', [PostController::class, 'getPost'], Access::permission('system:post:query'));
    $admin->get('/system/post/list-all-simple', [PostController::class, 'getSimplePostList'], Access::authenticated());
    $admin->get('/system/post/simple-list', [PostController::class, 'getSimplePostList'], Access::authenticated());
    $admin->get('/system/post/page', [PostController::class, 'getPostPage'], Access::permission('system:post:query'));
    $admin->get('/system/post/export-excel', [PostController::class, 'export'], Access::permission('system:post:export'));

    // system/dict-type、system/dict-data：DictTypeController、DictDataController（字典类型导出的权限码是
    // system:dict:query，同 Java）
    $admin->post('/system/dict-type/create', [DictTypeController::class, 'createDictType'], Access::permission('system:dict:create'));
    $admin->put('/system/dict-type/update', [DictTypeController::class, 'updateDictType'], Access::permission('system:dict:update'));
    $admin->delete('/system/dict-type/delete', [DictTypeController::class, 'deleteDictType'], Access::permission('system:dict:delete'));
    $admin->delete('/system/dict-type/delete-list', [DictTypeController::class, 'deleteDictTypeList'], Access::permission('system:dict:delete'));
    $admin->get('/system/dict-type/page', [DictTypeController::class, 'pageDictTypes'], Access::permission('system:dict:query'));
    $admin->get('/system/dict-type/export-excel', [DictTypeController::class, 'exportDictType'], Access::permission('system:dict:query'));
    $admin->get('/system/dict-type/get', [DictTypeController::class, 'getDictType'], Access::permission('system:dict:query'));
    $admin->get('/system/dict-type/list-all-simple', [DictTypeController::class, 'getSimpleDictTypeList'], Access::authenticated());
    $admin->get('/system/dict-type/simple-list', [DictTypeController::class, 'getSimpleDictTypeList'], Access::authenticated());
    $admin->post('/system/dict-data/create', [DictDataController::class, 'createDictData'], Access::permission('system:dict:create'));
    $admin->put('/system/dict-data/update', [DictDataController::class, 'updateDictData'], Access::permission('system:dict:update'));
    $admin->delete('/system/dict-data/delete', [DictDataController::class, 'deleteDictData'], Access::permission('system:dict:delete'));
    $admin->delete('/system/dict-data/delete-list', [DictDataController::class, 'deleteDictDataList'], Access::permission('system:dict:delete'));
    $admin->get('/system/dict-data/list-all-simple', [DictDataController::class, 'getSimpleDictDataList'], Access::authenticated());
    $admin->get('/system/dict-data/simple-list', [DictDataController::class, 'getSimpleDictDataList'], Access::authenticated());
    $admin->get('/system/dict-data/page', [DictDataController::class, 'getDictTypePage'], Access::permission('system:dict:query'));
    $admin->get('/system/dict-data/export-excel', [DictDataController::class, 'export'], Access::permission('system:dict:export'));
    $admin->get('/system/dict-data/get', [DictDataController::class, 'getDictData'], Access::permission('system:dict:query'));

    // system/menu：MenuController（菜单表忽略租户；删除与列表按当前租户）
    $admin->post('/system/menu/create', [MenuController::class, 'createMenu'], Access::permission('system:menu:create'));
    $admin->put('/system/menu/update', [MenuController::class, 'updateMenu'], Access::permission('system:menu:update'));
    $admin->delete('/system/menu/delete', [MenuController::class, 'deleteMenu'], Access::permission('system:menu:delete'));
    $admin->delete('/system/menu/delete-list', [MenuController::class, 'deleteMenuList'], Access::permission('system:menu:delete'));
    $admin->get('/system/menu/list', [MenuController::class, 'getMenuList'], Access::permission('system:menu:query'));
    $admin->get('/system/menu/list-all-simple', [MenuController::class, 'getSimpleMenuList'], Access::authenticated());
    $admin->get('/system/menu/simple-list', [MenuController::class, 'getSimpleMenuList'], Access::authenticated());
    $admin->get('/system/menu/get', [MenuController::class, 'getMenu'], Access::permission('system:menu:query'));

    // system/role：RoleController
    $admin->post('/system/role/create', [RoleController::class, 'createRole'], Access::permission('system:role:create'));
    $admin->put('/system/role/update', [RoleController::class, 'updateRole'], Access::permission('system:role:update'));
    $admin->delete('/system/role/delete', [RoleController::class, 'deleteRole'], Access::permission('system:role:delete'));
    $admin->delete('/system/role/delete-list', [RoleController::class, 'deleteRoleList'], Access::permission('system:role:delete'));
    $admin->get('/system/role/get', [RoleController::class, 'getRole'], Access::permission('system:role:query'));
    $admin->get('/system/role/page', [RoleController::class, 'getRolePage'], Access::permission('system:role:query'));
    $admin->get('/system/role/export-excel', [RoleController::class, 'export'], Access::permission('system:role:export'));
    $admin->get('/system/role/list-all-simple', [RoleController::class, 'getSimpleRoleList'], Access::authenticated());
    $admin->get('/system/role/simple-list', [RoleController::class, 'getSimpleRoleList'], Access::authenticated());

    // system/permission：PermissionController
    $admin->get('/system/permission/list-role-menus', [PermissionController::class, 'listRoleMenus'], Access::permission('system:permission:assign-role-menu'));
    $admin->post('/system/permission/assign-role-menu', [PermissionController::class, 'assignRoleMenu'], Access::permission('system:permission:assign-role-menu'));
    $admin->post('/system/permission/assign-role-data-scope', [PermissionController::class, 'assignRoleDataScope'], Access::permission('system:permission:assign-role-data-scope'));
    $admin->get('/system/permission/list-user-roles', [PermissionController::class, 'listUserRoles'], Access::permission('system:permission:assign-user-role'));
    $admin->post('/system/permission/assign-user-role', [PermissionController::class, 'assignUserRole'], Access::permission('system:permission:assign-user-role'));

    // system/user：UserController（get-import-template 在 Java 里没有权限注解，只要求登录；import 的导入逻辑在 UserImportController）
    $admin->post('/system/user/create', [UserController::class, 'createUser'], Access::permission('system:user:create'));
    $admin->put('/system/user/update', [UserController::class, 'updateUser'], Access::permission('system:user:update'));
    $admin->delete('/system/user/delete', [UserController::class, 'deleteUser'], Access::permission('system:user:delete'));
    $admin->delete('/system/user/delete-list', [UserController::class, 'deleteUserList'], Access::permission('system:user:delete'));
    $admin->put('/system/user/update-password', [UserController::class, 'updateUserPassword'], Access::permission('system:user:update-password'));
    $admin->put('/system/user/update-status', [UserController::class, 'updateUserStatus'], Access::permission('system:user:update'));
    $admin->get('/system/user/page', [UserController::class, 'getUserPage'], Access::permission('system:user:query'));
    $admin->get('/system/user/export-excel', [UserController::class, 'exportUserList'], Access::permission('system:user:export'));
    $admin->get('/system/user/get-import-template', [UserImportController::class, 'importTemplate'], Access::authenticated());
    $admin->post('/system/user/import', [UserImportController::class, 'importExcel'], Access::permission('system:user:import'));
    $admin->get('/system/user/list', [UserController::class, 'getUserList'], Access::permission('system:user:query'));
    $admin->get('/system/user/list-all-simple', [UserController::class, 'getSimpleUserList'], Access::authenticated());
    $admin->get('/system/user/simple-list', [UserController::class, 'getSimpleUserList'], Access::authenticated());
    $admin->get('/system/user/get', [UserController::class, 'getUser'], Access::permission('system:user:query'));
    $admin->get('/system/user/get-simple', [UserController::class, 'getSimpleUser'], Access::authenticated());
    $admin->get('/system/user/list-by-nickname', [UserController::class, 'getSimpleUserListByNickname'], Access::authenticated());

    // system/user/profile：UserProfileController
    $admin->get('/system/user/profile/get', [UserProfileController::class, 'getUserProfile'], Access::authenticated());
    $admin->put('/system/user/profile/update', [UserProfileController::class, 'updateUserProfile'], Access::authenticated());
    $admin->put('/system/user/profile/update-password', [UserProfileController::class, 'updateUserProfilePassword'], Access::authenticated());

    // system/login-log：LoginLogController
    $admin->get('/system/login-log/get', [LoginLogController::class, 'getLoginLog'], Access::permission('system:login-log:query'));
    $admin->get('/system/login-log/page', [LoginLogController::class, 'pageLoginLog'], Access::permission('system:login-log:query'));
    $admin->get('/system/login-log/export-excel', [LoginLogController::class, 'exportLoginLog'], Access::permission('system:login-log:export'));

    // system/operate-log：OperateLogController
    $admin->get('/system/operate-log/get', [OperateLogController::class, 'getOperateLog'], Access::permission('system:operate-log:query'));
    $admin->get('/system/operate-log/page', [OperateLogController::class, 'pageOperateLog'], Access::permission('system:operate-log:query'));
    $admin->get('/system/operate-log/export-excel', [OperateLogController::class, 'exportOperateLog'], Access::permission('system:operate-log:export'));

    // system/notice：NoticeController（push 经 Channel 交给网关）
    $admin->post('/system/notice/create', [NoticeController::class, 'createNotice'], Access::permission('system:notice:create'));
    $admin->put('/system/notice/update', [NoticeController::class, 'updateNotice'], Access::permission('system:notice:update'));
    $admin->delete('/system/notice/delete', [NoticeController::class, 'deleteNotice'], Access::permission('system:notice:delete'));
    $admin->delete('/system/notice/delete-list', [NoticeController::class, 'deleteNoticeList'], Access::permission('system:notice:delete'));
    $admin->get('/system/notice/page', [NoticeController::class, 'getNoticePage'], Access::permission('system:notice:query'));
    $admin->get('/system/notice/get', [NoticeController::class, 'getNotice'], Access::permission('system:notice:query'));
    $admin->post('/system/notice/push', [NoticeController::class, 'push'], Access::permission('system:notice:update'));

    // system/notify-template：NotifyTemplateController（模板 @TenantIgnore 表，请求仍按普通接口校验租户）
    $admin->post('/system/notify-template/create', [NotifyTemplateController::class, 'createNotifyTemplate'], Access::permission('system:notify-template:create'));
    $admin->put('/system/notify-template/update', [NotifyTemplateController::class, 'updateNotifyTemplate'], Access::permission('system:notify-template:update'));
    $admin->delete('/system/notify-template/delete', [NotifyTemplateController::class, 'deleteNotifyTemplate'], Access::permission('system:notify-template:delete'));
    $admin->delete('/system/notify-template/delete-list', [NotifyTemplateController::class, 'deleteNotifyTemplateList'], Access::permission('system:notify-template:delete'));
    $admin->get('/system/notify-template/get', [NotifyTemplateController::class, 'getNotifyTemplate'], Access::permission('system:notify-template:query'));
    $admin->get('/system/notify-template/page', [NotifyTemplateController::class, 'getNotifyTemplatePage'], Access::permission('system:notify-template:query'));
    $admin->get('/system/notify-template/list-all-simple', [NotifyTemplateController::class, 'getSimpleNotifyTemplateList'], Access::authenticated());
    $admin->get('/system/notify-template/simple-list', [NotifyTemplateController::class, 'getSimpleNotifyTemplateList'], Access::authenticated());
    $admin->post('/system/notify-template/send-notify', [NotifyTemplateController::class, 'sendNotify'], Access::permission('system:notify-template:send-notify'));

    // system/mail-account、system/mail-template、system/mail-log：邮件（三张表不带租户，请求仍按普通接口校验租户；精简列表另有 simple-list 别名）
    $admin->post('/system/mail-account/create', [MailAccountController::class, 'createMailAccount'], Access::permission('system:mail-account:create'));
    $admin->put('/system/mail-account/update', [MailAccountController::class, 'updateMailAccount'], Access::permission('system:mail-account:update'));
    $admin->delete('/system/mail-account/delete', [MailAccountController::class, 'deleteMailAccount'], Access::permission('system:mail-account:delete'));
    $admin->delete('/system/mail-account/delete-list', [MailAccountController::class, 'deleteMailAccountList'], Access::permission('system:mail-account:delete'));
    $admin->get('/system/mail-account/get', [MailAccountController::class, 'getMailAccount'], Access::permission('system:mail-account:query'));
    $admin->get('/system/mail-account/page', [MailAccountController::class, 'getMailAccountPage'], Access::permission('system:mail-account:query'));
    $admin->get('/system/mail-account/list-all-simple', [MailAccountController::class, 'getSimpleMailAccountList'], Access::authenticated());
    $admin->get('/system/mail-account/simple-list', [MailAccountController::class, 'getSimpleMailAccountList'], Access::authenticated());
    $admin->post('/system/mail-template/create', [MailTemplateController::class, 'createMailTemplate'], Access::permission('system:mail-template:create'));
    $admin->put('/system/mail-template/update', [MailTemplateController::class, 'updateMailTemplate'], Access::permission('system:mail-template:update'));
    $admin->delete('/system/mail-template/delete', [MailTemplateController::class, 'deleteMailTemplate'], Access::permission('system:mail-template:delete'));
    $admin->delete('/system/mail-template/delete-list', [MailTemplateController::class, 'deleteMailTemplateList'], Access::permission('system:mail-template:delete'));
    $admin->get('/system/mail-template/get', [MailTemplateController::class, 'getMailTemplate'], Access::permission('system:mail-template:query'));
    $admin->get('/system/mail-template/page', [MailTemplateController::class, 'getMailTemplatePage'], Access::permission('system:mail-template:query'));
    $admin->get('/system/mail-template/list-all-simple', [MailTemplateController::class, 'getSimpleMailTemplateList'], Access::authenticated());
    $admin->get('/system/mail-template/simple-list', [MailTemplateController::class, 'getSimpleMailTemplateList'], Access::authenticated());
    $admin->post('/system/mail-template/send-mail', [MailTemplateController::class, 'sendMail'], Access::permission('system:mail-template:send-mail'));
    $admin->get('/system/mail-log/page', [MailLogController::class, 'getMailLogPage'], Access::permission('system:mail-log:query'));
    $admin->get('/system/mail-log/get', [MailLogController::class, 'getMailLog'], Access::permission('system:mail-log:query'));

    // system/sms-channel、system/sms-template、system/sms-log：短信（四张表 @TenantIgnore，请求仍按普通接口校验租户）
    $admin->post('/system/sms-channel/create', [SmsChannelController::class, 'createSmsChannel'], Access::permission('system:sms-channel:create'));
    $admin->put('/system/sms-channel/update', [SmsChannelController::class, 'updateSmsChannel'], Access::permission('system:sms-channel:update'));
    $admin->delete('/system/sms-channel/delete', [SmsChannelController::class, 'deleteSmsChannel'], Access::permission('system:sms-channel:delete'));
    $admin->delete('/system/sms-channel/delete-list', [SmsChannelController::class, 'deleteSmsChannelList'], Access::permission('system:sms-channel:delete'));
    $admin->get('/system/sms-channel/get', [SmsChannelController::class, 'getSmsChannel'], Access::permission('system:sms-channel:query'));
    $admin->get('/system/sms-channel/page', [SmsChannelController::class, 'getSmsChannelPage'], Access::permission('system:sms-channel:query'));
    $admin->get('/system/sms-channel/list-all-simple', [SmsChannelController::class, 'getSimpleSmsChannelList'], Access::authenticated());
    $admin->get('/system/sms-channel/simple-list', [SmsChannelController::class, 'getSimpleSmsChannelList'], Access::authenticated());
    $admin->post('/system/sms-template/create', [SmsTemplateController::class, 'createSmsTemplate'], Access::permission('system:sms-template:create'));
    $admin->put('/system/sms-template/update', [SmsTemplateController::class, 'updateSmsTemplate'], Access::permission('system:sms-template:update'));
    $admin->delete('/system/sms-template/delete', [SmsTemplateController::class, 'deleteSmsTemplate'], Access::permission('system:sms-template:delete'));
    $admin->delete('/system/sms-template/delete-list', [SmsTemplateController::class, 'deleteSmsTemplateList'], Access::permission('system:sms-template:delete'));
    $admin->get('/system/sms-template/get', [SmsTemplateController::class, 'getSmsTemplate'], Access::permission('system:sms-template:query'));
    $admin->get('/system/sms-template/page', [SmsTemplateController::class, 'getSmsTemplatePage'], Access::permission('system:sms-template:query'));
    $admin->get('/system/sms-template/export-excel', [SmsTemplateController::class, 'exportSmsTemplateExcel'], Access::permission('system:sms-template:export'));
    $admin->get('/system/sms-template/list-all-simple', [SmsTemplateController::class, 'getSimpleSmsTemplateList'], Access::authenticated());
    $admin->get('/system/sms-template/simple-list', [SmsTemplateController::class, 'getSimpleSmsTemplateList'], Access::authenticated());
    $admin->post('/system/sms-template/send-sms', [SmsTemplateController::class, 'sendSms'], Access::permission('system:sms-template:send-sms'));
    $admin->get('/system/sms-log/page', [SmsLogController::class, 'getSmsLogPage'], Access::permission('system:sms-log:query'));
    $admin->get('/system/sms-log/export-excel', [SmsLogController::class, 'exportSmsLogExcel'], Access::permission('system:sms-log:export'));
    $admin->get('/system/sms-log/get', [SmsLogController::class, 'getSmsLog'], Access::permission('system:sms-log:query'));
    // system/sms/callback：SmsCallbackController（@PermitAll + @TenantIgnore）
    $admin->post('/system/sms/callback/aliyun', [SmsCallbackController::class, 'receiveAliyunSmsStatus'], Access::permitAllTenantIgnore());
    $admin->post('/system/sms/callback/tencent', [SmsCallbackController::class, 'receiveTencentSmsStatus'], Access::permitAllTenantIgnore());
    $admin->post('/system/sms/callback/huawei', [SmsCallbackController::class, 'receiveHuaweiSmsStatus'], Access::permitAllTenantIgnore());
    $admin->post('/system/sms/callback/qiniu', [SmsCallbackController::class, 'receiveQiniuSmsStatus'], Access::permitAllTenantIgnore());

    // system/area：AreaController（只要求登录）；用户 App 的地区树 AppAreaController（@PermitAll，不忽略租户）登记在 $app
    $admin->get('/system/area/tree', [AreaController::class, 'getAreaTree'], Access::authenticated());
    $admin->get('/system/area/get-by-ip', [AreaController::class, 'getAreaByIp'], Access::authenticated());
    $app->get('/system/tenant/get-by-website', [TenantController::class, 'getAppTenantByWebsite'], Access::permitAllTenantIgnore());
    $app->get('/system/dict-data/type', [DictDataController::class, 'getDictDataListByType'], Access::permitAll());
    $app->get('/system/area/tree', [AppAreaController::class, 'getAreaTree'], Access::permitAll());

    // system/notify-message：NotifyMessageController（「我的站内信」只要求登录）
    $admin->get('/system/notify-message/get', [NotifyMessageController::class, 'getNotifyMessage'], Access::permission('system:notify-message:query'));
    $admin->get('/system/notify-message/page', [NotifyMessageController::class, 'getNotifyMessagePage'], Access::permission('system:notify-message:query'));
    $admin->get('/system/notify-message/my-page', [NotifyMessageController::class, 'getMyNotifyMessagePage'], Access::authenticated());
    $admin->put('/system/notify-message/update-read', [NotifyMessageController::class, 'updateNotifyMessageRead'], Access::authenticated());
    $admin->put('/system/notify-message/update-all-read', [NotifyMessageController::class, 'updateAllNotifyMessageRead'], Access::authenticated());
    $admin->get('/system/notify-message/get-unread-list', [NotifyMessageController::class, 'getUnreadNotifyMessageList'], Access::authenticated());
    $admin->get('/system/notify-message/get-unread-count', [NotifyMessageController::class, 'getUnreadNotifyMessageCount'], Access::authenticated());

    // system/oauth2-client：OAuth2ClientController（客户端 @TenantIgnore 表，请求仍按普通接口校验租户）
    $admin->post('/system/oauth2-client/create', [OAuth2ClientController::class, 'createOAuth2Client'], Access::permission('system:oauth2-client:create'));
    $admin->put('/system/oauth2-client/update', [OAuth2ClientController::class, 'updateOAuth2Client'], Access::permission('system:oauth2-client:update'));
    $admin->delete('/system/oauth2-client/delete', [OAuth2ClientController::class, 'deleteOAuth2Client'], Access::permission('system:oauth2-client:delete'));
    $admin->delete('/system/oauth2-client/delete-list', [OAuth2ClientController::class, 'deleteOAuth2ClientList'], Access::permission('system:oauth2-client:delete'));
    $admin->get('/system/oauth2-client/get', [OAuth2ClientController::class, 'getOAuth2Client'], Access::permission('system:oauth2-client:query'));
    $admin->get('/system/oauth2-client/page', [OAuth2ClientController::class, 'getOAuth2ClientPage'], Access::permission('system:oauth2-client:query'));

    // system/social-client：SocialClientController（按租户；小程序订阅消息 send-subscribe-message 不登记，同 Go）
    $admin->post('/system/social-client/create', [SocialClientController::class, 'createSocialClient'], Access::permission('system:social-client:create'));
    $admin->put('/system/social-client/update', [SocialClientController::class, 'updateSocialClient'], Access::permission('system:social-client:update'));
    $admin->delete('/system/social-client/delete', [SocialClientController::class, 'deleteSocialClient'], Access::permission('system:social-client:delete'));
    $admin->delete('/system/social-client/delete-list', [SocialClientController::class, 'deleteSocialClientList'], Access::permission('system:social-client:delete'));
    $admin->get('/system/social-client/get', [SocialClientController::class, 'getSocialClient'], Access::permission('system:social-client:query'));
    $admin->get('/system/social-client/page', [SocialClientController::class, 'getSocialClientPage'], Access::permission('system:social-client:query'));

    // system/social-user：SocialUserController（本人的绑定、解绑与绑定列表只要求登录）
    $admin->post('/system/social-user/bind', [SocialUserController::class, 'bindSocialUser'], Access::authenticated());
    $admin->delete('/system/social-user/unbind', [SocialUserController::class, 'unbindSocialUser'], Access::authenticated());
    $admin->get('/system/social-user/get-bind-list', [SocialUserController::class, 'getSocialUserList'], Access::authenticated());
    $admin->get('/system/social-user/get', [SocialUserController::class, 'getSocialUser'], Access::permission('system:social-user:query'));
    $admin->get('/system/social-user/page', [SocialUserController::class, 'getSocialUserPage'], Access::permission('system:social-user:query'));

    // system/oauth2-token：OAuth2TokenController（删除经 AdminAuthService#logout，登录日志 LOGOUT_DELETE）
    $admin->get('/system/oauth2-token/page', [OAuth2TokenController::class, 'getAccessTokenPage'], Access::permission('system:oauth2-token:page'));
    $admin->delete('/system/oauth2-token/delete', [OAuth2TokenController::class, 'deleteAccessToken'], Access::permission('system:oauth2-token:delete'));
    $admin->delete('/system/oauth2-token/delete-list', [OAuth2TokenController::class, 'deleteAccessTokenList'], Access::permission('system:oauth2-token:delete'));
};
