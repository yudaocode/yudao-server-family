"""Java 9be291b8 任务日志实测响应、种子与请求顺序。"""

import os

JAVA_CONTRACT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "job_log_java_9be291b8.json")
# Java 契约的种子：(id, job_id, handler_name, handler_param, execute_index, begin, end, duration, status, result)，
# 日期均为 2025-02-03，create_time 统一 12:00:00；显式 ID 只在本轮一次性库里使用
CONTRACT_DAY = "2025-02-03 "
CONTRACT_ROWS = [
    (47000001, 71001, "fixedJobContractAlpha", None, 1, "09:00:00", None, None, 0, None),
    (47000002, 71001, "fixedJobContractAlpha", "fixed=1", 2, "10:00:00", "10:00:02", 2000, 1, "完成"),
    (47000003, 71002, "fixedJobContractBeta", "retry", 3, "11:00:00", "11:00:03", 3000, 2, "失败样本"),
]
CONTRACT_GETS = [("running", 47000001), ("success", 47000002), ("failure", 47000003), ("missing", 47000009)]
CONTRACT_PAGES = [
    ("all", {}), ("p1", {"pageNo": 1, "pageSize": 1}), ("p2", {"pageNo": 2, "pageSize": 1}),
    ("p3", {"pageNo": 3, "pageSize": 1}), ("beyond", {"pageNo": 4, "pageSize": 1}), ("jobA", {"jobId": 71001}),
    ("jobB", {"jobId": 71002}), ("jobMissing", {"jobId": 71003}), ("s0", {"status": 0}), ("s1", {"status": 1}),
    ("s2", {"status": 2}), ("handlerLike", {"handlerName": "ContractAlp"}),
    ("begin", {"beginTime": CONTRACT_DAY + "10:00:00"}), ("end", {"endTime": CONTRACT_DAY + "10:00:02"}),
    ("beginEnd", {"beginTime": CONTRACT_DAY + "10:00:00", "endTime": CONTRACT_DAY + "10:00:02"}),
    ("mixed", {"jobId": 71002, "status": 1}), ("early", {"endTime": CONTRACT_DAY + "09:00:00"}),
]
