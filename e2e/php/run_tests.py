"""PHP E2E 的用例入口：由 e2e/php/run.sh 以白名单环境调用。

共用的契约用例目前在 e2e/go（租户、登录、验证码三种模式、WebSocket、SSE），只读引用，不复制、不修改；
e2e/php 只放 PHP 专属的用例（ThinkPHP 路由加固、PHP 已登记的差异、推送网关）。两处的 e2e_support 都取 e2e/go 的同一份。
e2e/go 的用例随 Go 的实现演进；其中断言了 PHP 本阶段没有实现的功能的，按 EXCLUDED 显式排除并在输出里列出原因，
PHP 的实际行为由 e2e/php 的用例断言。
e2e/go 并发用例的持锁夹具（test_system_admin.PackageConsistencyTest.hold，起后台会话后固定等 1 秒）在加载后换成
held_lock.hold：确认后台会话已持锁再发被测请求，并断言被测请求确实等过行锁；断言与 SQL 语义不变。
e2e/go 文件存储用例（test_infra_file_storage）的配置写本轮网络里的容器名地址，用例进程自己的访问由 storage_hosts 改连
宿主机映射端口（run.sh --file-storage）。e2e/go 邮件用例（test_system_mail）的 SMTP 账号地址由 mail_hosts 改成 FPM 可达的
宿主机地址（E2E_MAIL_SMTP_HOST）。
用法：python3 -I -B run_tests.py <模块名>...（模块在 e2e/go 或 e2e/php 下）
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GO_DIR = os.path.join(os.path.dirname(HERE), "go")

# 排除清单：每项是（用例编号或用例类的若干写法，原因）（php/AGENTS.md 第 13 节「与 Java 的差异」）。写到类名时排除整个类。
# 同一项列出 e2e/go 已提交版本与工作区版本的不同名称，任一匹配即生效；所在模块已加载却一个都没匹配到时报错退出，
# 防止 e2e/go 改名后排除项悄悄失效。
EXCLUDED = [
    (("test_system_admin.WireTest.test_null_members_in_json_sets",),
     "契约差异（PHP 照 Java）：内置角色的 dataScopeDeptIds 含 null 时 Java 先 validateRoleForUpdate 返回 1002002003，"
     "Go 在绑定阶段按系统异常拒绝；其余断言由 e2e/php/test_php_system_wire.py 覆盖"),
    (("test_infra_apilog.AccessLogTest.test_success_and_filter_level_401",),
     "测试环境差异：PHP 经 Nginx 容器转发，user_ip 是容器网关地址而不是 127.0.0.1；"
     "其余列由 e2e/php/test_php_apilog.py 同样断言"),
    (("test_infra_apilog.AccessLogTest.test_unparsable_file_url_error_hides_url",),
     "异常列按语言取值（Go 的 errorString 类型名）；固定文案、不带原 URL 由 e2e/php/test_php_apilog.py 断言"),
    (("test_infra_file.FileConfigTest.test_test_upload",),
     "测试环境差异：LOCAL 的 basePath 是宿主机临时目录（容器里没有挂载）；DB、LOCAL 试连写入、下载读回与 S3 连不上时的"
     "系统异常由 e2e/php/test_php_file.py 断言"),
    (("test_infra_file_storage.FtpTest.test_modes_and_credentials",
      "test_infra_file_storage.FtpRelativeTest.test_modes_and_credentials"),
     "契约差异（PHP 照 Java）：Active 用主动模式读写，Go 没有实现主动模式按系统异常；主动模式读写与非法模式、错误密码、"
     "连不上的系统异常由 e2e/php/test_php_file_storage.py 断言"),
    (("test_infra_file_storage.SftpTest.test_missing_file_and_delete_missing",),
     "契约差异（php/AGENTS.md 第 9 节，同 Rust）：SFTP 删除幂等，文件已被别处删掉时删除记录成功（Java 的 rm 抛异常）；"
     "由 e2e/php/test_php_file_storage.py 断言，读取不存在的文件按系统异常由 SftpTest.test_upload_download_delete 覆盖"),
    (("test_infra_file.FileRecordTest.test_local_storage",),
     "LOCAL 的 basePath 是宿主机临时目录（容器里没有挂载）；LOCAL 上传、下载、删除由 e2e/php/test_php_file.py 断言"),
    (("test_auth_regressions.ParameterTokenTest.test_body_parameter_limits",),
     "部署差异：用例只发请求头和一段正文、声明的长度超过 2 MiB，Java、Go 不读正文直接响应；nginx 转给 FPM 前要收齐"
     "整个请求体，连接一直等到超时。multipart 超限、格式错误与 Spring 文件名的部分由 e2e/php/test_php_hardening.py 断言"),
    (("test_infra_apilog.ErrorLogTest.test_system_error_written_with_access_log",),
     "异常列按语言取值（PHP 的异常类名、函数名与文件名，与 Go 的类型名不同），由 e2e/php/test_php_apilog.py 断言"),
    (("test_infra_codegen.CodegenTest.test_preview_and_download",),
     "按语言取值：后端生成的是 PHP 文件（php/app/{模块}/{业务}/ 下 8 个文件），不是 Go 的 go/internal/... 文件；SQL 与 Vue3 "
     "文件、菜单 SQL 执行、zip 与错误分支的断言不变，由 e2e/php/test_php_codegen.py 断言"),
    (("test_system_ip.AreaTest.test_login_only",),
     "契约差异（php/AGENTS.md 第 13 节）：PHP 照 Java 登记了用户 App 地区树（@PermitAll，不忽略租户），用例按 Go 首版"
     "不登记断言匿名 401；PHP 匿名不带租户 400、带租户返回地区树。其余断言（只要求登录、两个接口未登录 401）与 App "
     "地区树由 e2e/php/test_php_area.py 断言"),
    (("test_system_sms.SmsCodeTest.test_disconnect_before_commit_sends_nothing",),
     "运行模型差异（php/AGENTS.md 第 7 节）：用例断言 Go 的做法——请求 ctx 随连接关闭取消、签发回滚、不留验证码也不发送。"
     "经 nginx 转发时客户端断开不中止 FPM 脚本，放行后签发照常提交；验证码模板所在渠道关闭，只写一条 IGNORE 发送日志、"
     "没有对外投递（实跑验证码、发送日志各 1 条，API 错误日志 0）。固定 Java 9be291b8 在真实 Tomcat、同样关闭渠道时"
     "同一端点的结果相同（验证码 1、IGNORE 发送日志 1、API 错误日志 0）；启用渠道后的投递两边都没有实测。PHP 的结果由 "
     "e2e/php/test_php_sms_disconnect.py 断言"),
    (("test_system_sms.SmsCodeTest.test_disconnect_after_commit_still_sends_once",),
     "运行模型差异（php/AGENTS.md 第 7 节）：计数断言与 PHP 相同（断开时验证码 1、发送日志 0，放行后各 1），"
     "Go 44d7463 另断言请求按取消结束、API 错误日志写「验证码已提交，请求已取消，短信在后台继续发送: context canceled」；"
     "PHP 的 FPM 脚本不因断开中止，请求不取消，实跑错误日志 0 条。渠道关闭，发送日志是 IGNORE、没有对外投递；固定 Java "
     "9be291b8 真实 Tomcat、关闭渠道时同样为验证码 1、IGNORE 发送日志 1、API 错误日志 0。PHP 的结果由 "
     "e2e/php/test_php_sms_disconnect.py 断言"),
    (("test_infra_job.JobCrudTest.test_create_get_update_status_delete",
      "test_infra_job.JobCrudTest.test_negative_explicit_id_rolls_back"),
     "处理器未登记：用例用 system 的 tokenCleanJob 与 demoJob 建任务、改处理器名，PHP 只登记 infra 的三个清理任务（php/AGENTS.md "
     "第 9 节），按 1_001_001_006 拒绝；创建、修改、状态切换、分页、下次触发时间、删除与负数编号回滚由 "
     "e2e/php/test_php_job.py 换用 PHP 已登记的处理器断言"),
    (("test_infra_job.JobExecutionTest.test_trigger_demo_job",),
     "处理器未登记：用例触发 system 的 demoJob（每个未删除租户一项「用户数量：N」），PHP 只登记 infra 的三个清理任务（php/AGENTS.md "
     "第 9 节），触发时按 NoSuchBeanDefinitionException 写失败日志"),
    (("test_infra_job.JobExecutionTest.test_clean_jobs_cutoff_on_five_tables",),
     "处理器未登记：用例用 system 的 tokenCleanJob 与五张表（含 system 的令牌表）断言清理截止值，PHP 没有登记 tokenCleanJob；"
     "infra 三个清理处理器的截止值与删除由集成测试 JobLogServiceTest 与 JobExecutionTest 在真库上验证"),
    (("test_infra_job.JobConcurrencyTest.test_concurrent_create_and_rename_same_handler",
      "test_infra_job.JobConcurrencyTest.test_one_shot_fires_when_last_time_passes_during_write"),
     "处理器未登记：用例用 system 的 tokenCleanJob 建任务，PHP 没有登记；处理器名并发创建串行由 e2e/php/test_php_job.py 与"
     "集成测试 JobServiceTest（MySQL 命名锁）断言，一次性表达式的触发由 e2e/php/test_php_job_schedule.py 断言"),
    (("test_infra_job.JobConcurrencyTest.test_pause_and_delete_commit_when_client_disconnects",
      "test_infra_job.JobConcurrencyTest.test_delete_cancels_queued_trigger",
      "test_infra_job.JobConcurrencyTest.test_sync_cancels_queued_trigger_of_removed_job"),
     "调度语义差异（php/AGENTS.md 第 13 节）：用例把未登记处理器的任务直接写库后经「状态切换」开启并期望按 Cron 触发、写失败"
     "日志；PHP 的对齐只调度处理器已登记的开启任务（「同步」才调度未登记的），该任务不会触发。写库被锁阻塞时客户端断开、"
     "删除取消排队的手动触发在 PHP 里是另一个模型：FPM 不持有调度状态，由 e2e/php/test_php_job_schedule.py 换用已登记"
     "的处理器断言占用、跳过与排队"),
] + [
    ((f"test_infra_datasource.DataSourceConfigTest.{name}",),
     "测试环境差异：用例按服务跑在宿主机写库地址 127.0.0.1:映射端口（E2E_DB_PORT），PHP 的 FPM 在容器里，要用本轮网络里"
     "的 MySQL 容器名:3306（主库展示同样是这个地址）；断言不变，由 e2e/php/test_php_datasource.py 换成该地址执行")
    for name in ("test_master", "test_crud", "test_delete_list", "test_connection_failures", "test_validation_and_permission")
]


def _excluded_entry(test_id):
    for index, (ids, _) in enumerate(EXCLUDED):
        for key in ids:
            if test_id == key or test_id.startswith(key + "."):
                return index
    return None


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def main(names):
    if not names:
        print("用法：run_tests.py <模块名>...", file=sys.stderr)
        return 2
    # e2e/php 在前：PHP 专属模块优先；e2e_support 只存在于 e2e/go
    sys.path[:0] = [HERE, GO_DIR]
    import held_lock  # 依赖上面的路径（e2e_support 在 e2e/go）
    import storage_hosts
    import mail_hosts
    loaded = unittest.defaultTestLoader.loadTestsFromNames(names)
    suite = unittest.TestSuite()
    excluded = []
    modules = set()
    matched = set()
    for test in _flatten(loaded):
        modules.add(test.id().split(".", 1)[0])
        entry = _excluded_entry(test.id())
        if entry is None:
            suite.addTest(test)
        else:
            excluded.append((test.id(), entry))
            matched.add(entry)
    # 只核对本次请求覆盖到的排除项：只跑模块里的一个类或用例（如 test_system_admin.PackageConsistencyTest）时，
    # 同模块其它类的排除项不在加载范围内，不算失配
    stale = [ids for index, (ids, _) in enumerate(EXCLUDED)
             if index not in matched and ids[0].split(".", 1)[0] in modules
             and any(ids[0] == name or ids[0].startswith(name + ".") for name in names)]
    if stale:
        for ids in stale:
            print(f"排除项没有匹配到用例（e2e/go 可能改了名称）：{' / '.join(ids)}", file=sys.stderr)
        return 2
    for test_id, entry in excluded:
        print(f"排除 {test_id}：{EXCLUDED[entry][1]}", file=sys.stderr)
    patched = held_lock.install(sys.modules)
    if patched:
        print(f"夹具替换 {patched}：后台会话确认持锁后再发被测请求（e2e/php/held_lock.py）", file=sys.stderr)
    patched = storage_hosts.install(sys.modules)
    if patched:
        print(f"夹具替换 {patched}：容器名地址改连宿主机映射端口、Host 头不变（e2e/php/storage_hosts.py）", file=sys.stderr)
    patched = mail_hosts.install(sys.modules)
    if patched:
        print(f"夹具替换 {patched}：SMTP 账号的 127.0.0.1 改为 FPM 可达的宿主机地址（e2e/php/mail_hosts.py）", file=sys.stderr)
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stderr).run(suite)
    print(f"运行 {result.testsRun} 个，排除 {len(excluded)} 个", file=sys.stderr)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
