# 仅在会执行启动调度断言的独立 E2E 库里，服务启动前写入每秒触发的未登记任务。
seed_startup_job() {
  local query="$1" kind="$2" id=NULL
  shift 2
  [[ -z "${E2E_NATIVE:-}" ]] || return 0
  local IFS=,
  local selected="${E2E_ONLY:-$*}"
  if [[ -n "$selected" ]]; then
    case ",$selected," in
      *,test_infra_job,*|*,test_infra_job.JobExecutionTest,*|*,test_infra_job.JobExecutionTest.test_startup_skip_and_sync_schedules_unknown_handlers,*) ;;
      *) return 0 ;;
    esac
  elif [[ test_infra_job.py != ${TEST_PATTERN:-test_*.py} ]]; then
    return 0
  fi

  if [[ "$kind" =~ ^(postgresql|kingbase|highgo|opengauss|mogdb|gaussdb|vastbase|polardb)$ ]]; then
    id="nextval('infra_job_seq')"
  fi
  # SQL Server 的自增列不能写 NULL
  local columns="id, " value="$id, "
  if [[ "$kind" == sqlserver ]]; then columns="" value=""; fi
  "$query" "INSERT INTO infra_job (${columns}name, status, handler_name, cron_expression)
            VALUES (${value}'e2e startup', 1, 'e2eStartupMissingJob', '* * * * * ?');" >/dev/null
}
