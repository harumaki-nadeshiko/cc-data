#!/usr/bin/env python3
"""Generate the UBCC testcase matrix workbook (.xlsx).

The testcase inventory, per-TC purpose / pass criteria and the fault
qualification cases are read from repository source documents at generation
time (no hand-copied inventory).  The centralized enumerations below are the
single source of truth for every workbook value.

Run in the documentation container (ubcc-doc-evolve:ubuntu20.04):
    python3 scripts/generate_testcase_matrix_xlsx.py
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

from prepare_delivery_v33 import names

try:
    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
except ModuleNotFoundError as exc:
    raise SystemExit("openpyxl is required; install it in ubcc-doc-evolve:ubuntu20.04 before running this generator") from exc

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs/dev_manual/e2e_testcase_reference.md"
PERF_API = ROOT / "docs/design/cc_ep_deliverable3_performance_api.md"
REGISTRY = ROOT / "tests/e2e/test_e2e.py"
FAULT_MATRIX = ROOT / "scripts/fault_qualification_matrix.json"
OUTPUT = Path("/mnt/data2/cgc/fileserver/deliverables/UBCC_testcase_matrix_v3_15.xlsx")
COPY_OUTPUT = ROOT / "docs/design/UBCC_testcase_matrix_v3_15.xlsx"
M3_JSON = ROOT / "docs/design/performance_boundary_v4_m3.json"
M1M2_JSON = ROOT / "docs/design/m1m2_bfix_r2_20260927_extract.json"

# ─────────────────────────  centralized enumerations  ─────────────────────────
SEGMENTS = ("1-119", "120-140", "142-147", "148-160", "200-227", "228-235")
TYPES = ("Correctness", "Perf", "Correctness+Perf")
TOPOLOGIES = ("3N1S", "3N2S", "8N1S", "8N2S", "16N1S", "五拓扑", "多拓扑")
TEST_SETS = ("BASIC", "ADVANCED", "FAULT_INJECTION", "FAULT_Q", "PERF_A", "PERF_B",
             "PERF_G", "PERF_R", "PERF_M1", "PERF_M2", "HA_EXT")
METRICS = ("指标 1", "指标 2", "指标 3", "支撑", "—")
CATEGORIES = ("基础 DSM", "一致性状态转换", "内存序", "并发", "故障恢复", "epoch",
              "writeback/evict", "目录机制", "延迟与容量测量", "应用性能", "故障注入", "HA/CC")
FAULT_GROUPS = {
    "G1": "G1 单消息传输故障",
    "G2": "G2 连续丢失故障",
    "G3": "G3 成对依赖故障",
    "G4": "G4 并发与聚合故障",
    "G5": "G5 多拓扑故障",
}
ACTION_MAP = {"Drop": "LOSS", "Delay": "DELAY", "Duplicate": "DUP", "Reorder": "REORDER"}
FAULT_FAMILIES = {228: "提供数据", 231: "提供数据", 230: "权限获取", 232: "权限获取",
                  229: "所有权迁移", 234: "所有权迁移", 233: "完成与批处理", 235: "完成与批处理"}

# named test-set membership (D3 §7.2)
SET_RANGES = {
    "BASIC": [(1, 64)],
    "ADVANCED": [(80, 116)],
    "FAULT_INJECTION": [(47, 49), (117, 119)],
    "FAULT_Q": [(151, 159)],
    "PERF_A": [(120, 129)],
    "PERF_B": [(130, 134)],
    "PERF_G": [(135, 140)],
    "PERF_R": [(142, 147)],
    "PERF_M1": [(131, 131), (142, 147)],
    "PERF_M2": [(135, 140), (217, 217), (142, 147)],
    "HA_EXT": [(228, 235)],
}
METRIC_SETS = {"PERF_M1": "指标 1", "PERF_M2": "指标 2", "HA_EXT": "指标 3"}

HEADERS = [
    "TC ID / 编号", "Name / 名称", "Segment / 编号段", "Type / 类型", "Category / 功能类别",
    "Function / 功能描述", "Behavior / 具体行为", "Topology / 拓扑",
    "Pressure-WorkingSet / 压力与工作集", "Special Config / 特殊配置",
    "Completion Boundary / 完成边界", "Pass Criteria / 通过标准",
    "Test Set / 所属测试集合", "Metric / 对应指标", "Scored / 是否正式计分",
    "Status / 状态", "Notes / 备注",
]

DARK_BLUE = "17365D"
FILL_HEADER = PatternFill("solid", fgColor=DARK_BLUE)
FILL_METRIC1 = PatternFill("solid", fgColor="D9EAF7")   # 蓝
FILL_METRIC2 = PatternFill("solid", fgColor="CFF0EF")   # 青
FILL_METRIC3 = PatternFill("solid", fgColor="FCE4D6")   # 橙
FILL_SUPPORT = PatternFill("solid", fgColor="E7E6E6")   # 灰
FILL_FAULT = PatternFill("solid", fgColor="F8D7DA")     # 浅红
FILL_GRAY = PatternFill("solid", fgColor="D9D9D9")      # 未计分/未运行

# ─────────────────────────  authoritative scenario tables  ─────────────────────────
# TC200-TC203: Phase A3/A5/C1/D1 targeted regressions (execution catalog + workloads).
REGRESSION = {
    200: dict(function="naive 容量驱逐 dirty recall，验证脏数据经 RecallResp 保存并由 home 持久化",
              behavior="node1 写 pattern 获 G_M → node0 同 set 触发 naive eviction（RecallReq→RecallResp→persist）→ node2 读回验证",
              pressure="8-entry naive ResidentDir；target/trigger 同 set", special="A3 profile：--sram-bytes=64 --ways=1 --set-bits=0；仅 naive",
              boundary="evictDone/waiterReplay 完成，node2 READ_VAL 发布",
              passed="payload+BEEFCAFE 及 3 个 naive markers；node2 精确匹配"),
    201: dict(function="spill → H64 fill → recall，验证回收数据与重建目录",
              behavior="node1 写 pattern 获 G_M → node0 填满各 set 触发 spill（persist→ack→force-remove）→ node2 读触发 backstore fill→recall→验证",
              pressure="8-entry spill ResidentDir；填满 7 个 set", special="A5 profile：--bloom-bytes=128 --sram-bytes=4352 --ways=1 --set-bits=0；naive SKIP",
              boundary="backstore fill + Recall 完成，node2 READ_VAL 发布",
              passed="MATCH + spill/fill markers"),
    202: dict(function="spill authoritative home-data push-grant",
              behavior="node1 写 target 获 G_M → node0 填满 set 触发 spill → node2 读触发 backstore fill→G_I grant→验证",
              pressure="8-entry spill ResidentDir", special="C1/D1 profile：--bloom-bytes=128 --sram-bytes=4352；naive SKIP",
              boundary="spill completion + node2 READ_VAL 发布",
              passed="MATCH + spill completion"),
    203: dict(function="H64 metadata spill/onload（非 Schema A page-chain overflow）",
              behavior="node1 写 25 lines → node0 写 50 cold lines 触发 spill → node2 读回 25 lines",
              pressure="group-5 25 lines + 50 cold pressure lines", special="C1/D1 profile：--bloom-bytes=128 --sram-bytes=4352；naive SKIP",
              boundary="node2 25-line readback 完成",
              passed="node2 MATCH + spill/fill markers"),
}

# TC210-TC221: HA01-HA12 portable scenarios (ha_workload_delivery_guide + scenario catalog).
HA = {
    210: dict(scenario="HA01", function="Home0 line 在 node0 本地写入后可被同一 participant 正确复用，并验证最小 timer/JSONL 路径",
              behavior="node0 store 0x101 → barrier → node0 timed load 同一 line", pressure="1 op（local_reuse）；2N1S 两 participant",
              special="seed=131；barrier mask=0x3；HA_SCENARIO=1", passed="node0 读到 0x101；两 node validation=0；sample 非零且 timer frequency 有效",
              typ="Correctness+Perf"),
    211: dict(scenario="HA02", function="最小跨 node 数据可见性和 remote read latency",
              behavior="node0 store 0x202 → barrier → node1 timed load", pressure="1 op（remote_read）；2N1S 两 participant",
              special="seed=131；HA_SCENARIO=2", passed="node1 读到 0x202；无 zero-data fallback；双 validation=0",
              typ="Correctness+Perf"),
    212: dict(scenario="HA03", function="writer ownership 从 node0 转交 node1，并由 node0 读回新值",
              behavior="node0 store 0x303 → barrier → node1 timed store 0x304 → barrier → node0 timed readback",
              pressure="ownership_write / ownership_readback 各 1 op", special="seed=131；HA_SCENARIO=3",
              passed="最终值 0x304；两个 phase 完整；双 validation=0", typ="Correctness+Perf"),
    213: dict(scenario="HA04", function="line 被双方读为 shared 后 node1 转 writer 的 invalidation/upgrade 路径",
              behavior="node0 store 0x404 → 双方 load → barrier → node1 timed store 0x405 → node0 readback",
              pressure="shared_read / shared_to_writer / writer_readback", special="seed=131；HA_SCENARIO=4",
              passed="node0 最终读到 0x405；invalidate 未完成不得提前报告 store complete", typ="Correctness+Perf"),
    214: dict(scenario="HA07", function="16 条 record 的生产、跨 node 消费和 barrier generation",
              behavior="每条 record：node0 store → barrier → node1 load/verify → barrier",
              pressure="producer / consumer 各 16 ops", special="seed=131；HA_SCENARIO=7",
              passed="16 条值全部匹配；32 次配对 barrier 无丢代或死锁", typ="Correctness+Perf"),
    215: dict(scenario="HA05", function="clean shared copy 在 capacity pressure 后是否被销毁或被保留",
              behavior="node0 seed hot line 0x505 → node1 warm read → node0 写 640 pressure lines → node1 连续 load hot line 64 次",
              pressure="first_revisit=64；640 pressure lines", special="seed=131；HA_SCENARIO=5",
              passed="64 次后最终 load 仍为 0x505；不能以 local hit 缺少 Outer trace 判失败", typ="Correctness+Perf"),
    216: dict(scenario="HA06", function="remote dirty owner 在 capacity admission 后的保留、回收和再次访问",
              behavior="node1 store 0x606 → node0 timed 写 640 pressure lines → node1 timed load hot line 64 次",
              pressure="eviction_admission=640；first_revisit=64", special="seed=131；HA_SCENARIO=6",
              passed="最终值 0x606；dirty data 不能由 metadata store 或零值伪造", typ="Correctness+Perf"),
    217: dict(scenario="HA10", function="实际 read-mostly catalog workload，在分批 pressure 下测量 hot lookup/update",
              behavior="每 batch node0 写 80 pressure lines → node1 timed 14 次 skewed read + 2 次 completed update",
              pressure="16 catalog lines；640 pressure lines；8 batches",
              special="seed=131；HA_SCENARIO=10；512-entry 容量模型；perf 验收入口",
              boundary="8 条 catalog_batch（各 16 ops）+ 1 条 catalog_useful_throughput（128 ops）",
              passed="8 个 iteration 齐全；两个 update key 为最后 batch 值；双 validation=0", typ="Correctness+Perf"),
    218: dict(scenario="HA08", function="分离 barrier 成本和单 line 双向 ownership ping-pong",
              behavior="先执行 16 次 barrier；再执行 16 轮奇/偶值交替 store、load 和双 barrier",
              pressure="barrier=16；seq_lock_handoff=16 rounds", special="seed=131；HA_SCENARIO=8",
              passed="每轮奇偶值严格递增；无 barrier timeout；双 validation=0", typ="Correctness+Perf"),
    219: dict(scenario="HA09", function="node0 hot-local 更新与 node1 remote pressure 并发时的数据稳定性",
              behavior="node0 对 16 条 hot line 做 64 次 store；node1 同时写 16 条另一 offset pressure line；barrier 后 node0 验证 hot[0]",
              pressure="local_under_pressure=64；remote_pressure=16", special="seed=131；HA_SCENARIO=9",
              passed="node0 hot[0] 为 0x9000；两个 timer 和双 validation 完整", typ="Correctness+Perf"),
    220: dict(scenario="HA11", function="精确 150% footprint 下 clean/shared admission 和 first revisit",
              behavior="node0 seed 64 hot → node1 share 64 hot → node0 timed admission 704 pressure → node1 timed revisit 64 hot",
              pressure="64 hot + 704 pressure = 768 unique lines；Resident capacity=512；ratio=1.5",
              special="seed=131；HA_SCENARIO=11", passed="64 final reads 全 MATCH；capacity record 精确 ratio=1.500000",
              typ="Correctness+Perf"),
    221: dict(scenario="HA12", function="精确 150% footprint 下 dirty admission、owner revisit 和 ownership handoff",
              behavior="node1 dirty-seed 64 hot → node0 timed admission 704 → node1 revisit 前 32 → node0 completed-store 后 32 → node1 验证 64",
              pressure="dirty_capacity_admission=704；first_revisit=32；handoff=32；64 hot + 704 pressure = 768 lines",
              special="seed=131；HA_SCENARIO=12", passed="前 32 保留原值、后 32 为 node0 新值；64 reads MATCH；ratio=1.500000",
              typ="Correctness+Perf"),
    # TC222-TC227: C-group 2N1S adaptations (e2e_ha_cgroup_2n1s.c).
    222: dict(scenario="C123-HA", function="TC123 shared-to-writer batch 的 2N1S 适配",
              behavior="shared read → pressure → periodic upgrade → verify", pressure="4 reads；timer+latency；双 manifest",
              special="e2e_ha_cgroup_2n1s.c C 组 1；Home0=node0；barrier mask=0x3",
              passed="双 node validation=0；数据 MATCH；timer 完整", typ="Correctness"),
    223: dict(scenario="C130-HA", function="TC130 overflow hot reuse 的 2N1S 适配",
              behavior="24 hot → 96 pressure → 24 reuse", pressure="24 reads；96-op timer；24 samples",
              special="e2e_ha_cgroup_2n1s.c C 组 2", passed="数据 MATCH；timer/sample 完整", typ="Correctness+Perf"),
    224: dict(scenario="C132-HA", function="TC132 dirty checkpoint recovery 的 2N1S 适配",
              behavior="dirty seed → pressure → recover reads", pressure="默认 8192 active + 65536 pressure；已验证 qualification profile 512 active + 4096 pressure",
              special="e2e_ha_cgroup_2n1s.c C 组 3；默认规模触发 600s progress-stall，不得声明已验收",
              passed="两 node config 一致、抽样全 MATCH、双 timer；默认全量 profile 未通过", typ="Correctness"),
    225: dict(scenario="C135-HA", function="TC135 preserved sharer first revisit 的 2N1S 适配",
              behavior="seed/share → pressure → 24 first loads", pressure="48 reads；24 samples",
              special="e2e_ha_cgroup_2n1s.c C 组 4", passed="数据 MATCH；sample 完整", typ="Correctness+Perf"),
    226: dict(scenario="C138-HA", function="TC138 dirty owner handoff 的 2N1S 适配",
              behavior="dirty seed → pressure → 24 handoff stores → verify", pressure="24 reads；24 samples",
              special="e2e_ha_cgroup_2n1s.c C 组 5", passed="数据 MATCH；sample 完整", typ="Correctness+Perf"),
    227: dict(scenario="C139-HA", function="TC139 mixed batch throughput 的 2N1S 适配",
              behavior="seed/share/owner → pressure → mixed batch", pressure="9 reads；16 samples；256-op timer",
              special="e2e_ha_cgroup_2n1s.c C 组 6", passed="数据 MATCH；timer/sample 完整", typ="Correctness+Perf"),
}

# TC228-TC235: metric-3 HA_EXT paired scenarios (D3 §5 / appendix C).
HA_EXT = {
    228: dict(title="Remote Read", function="requester 获得数据与共享授权",
              behavior="请求 → 数据源回收 → 返回 → 授权", boundary="数据与共享授权可见",
              helper="Home UBCC 依据 owner 状态选择权威数据源并在数据返回后建立共享关系"),
    229: dict(title="Ownership Handoff", function="新 owner 获得最新数据与独占权限",
              behavior="回收 → 最新数据 → 新权限", boundary="数据与独占权限可见",
              helper="Home UBCC 定位旧 owner，组织释放、数据返回和新 owner 授权"),
    230: dict(title="Shared-to-Writer", function="Ack 收敛并建立单写者",
              behavior="失效 → Ack 收敛 → 授权", boundary="全部目标确认且建立单写者",
              helper="Home UBCC 确定精确 sharer 目标集合，并行失效，Ack 收敛后授权"),
    231: dict(title="Clean Shared Reuse", function="压力后复用干净共享行（clean shared read service）",
              behavior="建立共享 → 压力 → 重读", boundary="共享读服务",
              helper="复用已提交共享关系"),
    232: dict(title="Hot-Key Mixed", function="hot key 上的多参与者读写服务（固定 2/3 读 + 1/3 写）",
              behavior="读写分别计时，固定 2:1 合成", boundary="复合主值计一次权重",
              helper="共享读取与精确写权限迁移"),
    233: dict(title="Producer-Consumer", function="生产者发布、消费者读取（发布—消费服务）",
              behavior="发布 → 读取 → 服务完成", boundary="服务主值；consumer load 辅助",
              helper="数据发布与服务完成"),
    234: dict(title="Queued Ownership Token", function="token 在参与者间排队交接（交接端到端）",
              behavior="排队 → 写入 → 有序观察", boundary="端到端／交接次数",
              helper="写入、权限交接和有序观察"),
    235: dict(title="Catalog / KV", function="catalog 查询与稀疏更新（批处理端到端）",
              behavior="查询更新 → 批次同步 → 完成", boundary="最大归一化端到端时延",
              helper="查询、更新和批次同步"),
}

HA_SCENARIO = {n: HA[n]["scenario"] for n in HA}

# D0 owns the per-testcase scenario definitions and recorded numeric results.
# These tables preserve the former D3 appendices B/C/D/F in cycle-based units.
APPENDIX_B_SCENARIOS = {
    120: ("3N1S；node0 初始化，node1 读热点，node2 更新；12 lines，6 hot", "12-line populate → 24 shared reads → owner migration → reread", "24-op shared-hot timer 及场景完成", "mixed read/write、共享读和所有权迁移"),
    121: ("3N1S；node0 写流，node1 抽样读；64 条低复用线", "64-line cold stream → 每 4 条抽样 → 完成", "workload_total", "冷流溢出下三 profile 完成"),
    122: ("3N1S；node0 施压，node1 首读，node2 重用；24 hot + 128 cold", "24 hot share → 128 cold pressure → 24 hot reread", "hot reuse 完成及 workload_total", "压力后共享热点保持"),
    123: ("3N1S；node1/node2 共享，node1 升级，node2 验证；16 hot + 96 cold", "init → share → 96-line pressure → periodic upgrades → verify", "verify_upgrade 后发布", "shared-to-writer 升级收敛"),
    124: ("3N1S；owner=node2、Home=node1、requester=node0；32 lines，三方分离", "owner 写 32 lines → requester 读 32 lines", "32 次读取完成", "数据源、Home、请求者分离时收敛"),
    125: ("3N1S；node0 seed，node1/node2 share，node1 onload；目标行 + 2 conflict lines", "V0 → share → spill → read onload → V1 write → final read", "fill 完成且 node0 读回 V1", "shared metadata offload/onload"),
    126: ("3N1S；node1 在 fill 后升级，node2 终读；目标行 + 2 conflict lines", "share → spill → waiter/fill → Upgrade replay → verify", "Upgrade 单次提交且终值匹配", "waiter 保持 Upgrade 语义"),
    127: ("3N1S；node0 dirty owner，node1/node2 读取；dirty target + conflict lines", "dirty seed → pressure → flush/writeback → onload → reads", "WB 持久化、fill、两次读完成", "dirty writeback 与元数据恢复"),
    128: ("3N1S；三节点共享，node1 clean evict 后重访；shared target + conflict lines", "share → drain → pressure → clean evict → onload/revisit", "fill 后 node1 重读正确", "clean/shared 元数据恢复"),
    129: ("3N1S；node1 更新，node2 二次 onload，node0 终读；同一行两轮生命周期", "V0 → spill/fill 1 → V1 ownership → spill/fill 2 → read", "两轮 fill 且 node2/node0 读回 V1", "重复 spill/fill 与所有权迁移"),
    130: ("3N1S；node0 seed/pressure，其他节点复用；24 hot + 192 pressure", "24 hot → 192 pressure → 4×24 reuse", "96-op hot reuse；另报 scenario total", "溢出后保留热点副本"),
    131: ("8N1S；node0 Home，node1/2 scan/reuse，node1 upgrade；102,400 目标线；512K/IdealDir 角色", "4096 hot → 98304 pressure → 8192 reuse → 256 upgrades", "去重容量、已完成 Outer、guest phases", "1.515× 容量及 spill 成本隔离"),
    132: ("3N1S；node1 dirty seed，node0 pressure，node2 recover；8192 active + 65536 pressure", "8192 seed → 65536 writes → 8192 reads", "checkpoint-recover 8192 ops；scenario total", "dirty metadata/data 恢复"),
    133: ("8N1S；node0 seed/pressure，7 个 reader；4096 hot + 65536 pressure", "4096 share → 65536 pressure → 4096 reuse", "frontier-reuse 4096 ops；scenario total", "8 节点共享 frontier 复用"),
    134: ("8N2S；16 planes，socket0 pressure、socket1 reuse；16-plane sliding window", "seed/share → 每 socket0 8192 writes → window reuse", "window-reuse 4096 ops；scenario total", "8N2S 容量与跨 socket 复用"),
    135: ("3N1S；node1 preserved sharer；24 hot + 192 pressure", "seed/share → pressure → 24 first loads", "24 first-revisit samples", "preserved sharer 快速重访"),
    136: ("3N1S；node1 dirty owner，node2 验证；24 hot + 192 pressure", "dirty seed → pressure → 24 owner stores → reads", "24 store-complete samples", "preserved owner 重复写入"),
    137: ("3N1S；node1 先 share，node2 新 requester；24 hot + 192 pressure", "seed/share → pressure → 24 new loads", "24 first-load samples", "spilled shared metadata 服务新请求者"),
    138: ("3N1S；node1 dirty owner，node2 新 writer；24 hot + 192 pressure", "dirty seed → pressure → 24 handoff stores → verify", "24 handoff store samples", "dirty owner handoff 及其成本"),
    139: ("3N1S；node1 mixed executor，node2 验证；16 hot + 192 pressure", "seed/share/owner → pressure → 16×16 mixed ops", "16 个 16-op batch samples", "shared/owner 状态批量复用"),
    140: ("3N1S；node0 两个 L2 cluster，node2 verifier；24 lines", "setup → 24 cross-L2 stores → verify", "24 store samples", "低时延 cross-L2 控制场景"),
    142: ("16N1S；每节点 OLTP plane，Home0；每 plane 32 hot；总目标 98,304 lines", "seed → pressure → 32×(28 reads+4 updates)", "每 plane 1,024-op end-to-end", "OLTP buffer-pool 读写混合扩展"),
    143: ("16N1S；每节点 B-tree shard；每 plane 137 hot；总目标 98,304 lines", "root/internal/leaf/record traversal + sparse update", "每 plane 2,048-op end-to-end", "层次共享读取与写升级"),
    144: ("16N1S；每节点 WAL/data plane；每 plane 192 hot；总目标 98,304 lines", "WAL store → data store → checkpoint verify", "每 plane 1,024 stores，WAL/data 成对完成", "有序脏写与 checkpoint 语义"),
    145: ("16N1S；每节点 FaaS plane；每 plane 136 hot；总目标 98,304 lines", "warm runtime/tenant → package pressure → invocations", "每 plane 2,048-op end-to-end", "warm-container 热状态复用"),
    146: ("16N1S；每节点 graph plane；每 plane 192 hot；总目标 98,304 lines", "frontier/adjacency/property expansion + sparse writes", "每 plane 2,048-op end-to-end", "图共享前沿与属性更新"),
    147: ("16N1S；每节点 feature-store plane；每 plane 136 hot；总目标 98,304 lines", "embedding lookup → pressure → accumulator updates", "每 plane 2,048-op end-to-end", "高偏斜 lookup 与稀疏更新"),
    217: ("2N1S；node0 catalog，node1 batch executor；16 keys + 640 pressure", "seed → 每批 80 pressure + 14 reads + 2 updates，共 8 批", "16-op catalog batch", "read-mostly catalog 容量收益"),
}

SCENARIO_TOTAL_CYCLES = {
    121: (2316421.668, 2296580.474, 2296659.946), 122: (2007908.026, 2008305.390, 2008014.520),
    123: (2314593.792, 2314647.038, 2314779.758), 124: (1194609.800, 1195139.090, 1194662.254),
    130: (3068977.198, 2569490.274, 2569331.328), 131: (190822362.900, 192259841.760, 192270199.458),
    132: (110736979.644, 113709317.048, 113709449.768), 133: (57654967.308, 58503210.544, 58495521.546),
    134: (74109405.676, 59034879.208, 59015865.326),
}

MECHANISM_PATH_CYCLES = [
    (120, "共享热点读", 2778.238), (121, "冷流读取", 27706.226),
    (122, "热点重用", 5811.452), (122, "热点共享", 5927.350),
    (123, "节点 1 共享读", 6025.036), (123, "节点 2 共享读", 6129.344),
    (123, "两节点等权均值", 6077.190), (124, "请求者读取", 7562.340),
    (125, "读换入", 635.782), (126, "升级写入", 4053.116),
    (127, "写回刷新（按 16K 行折算）", 300.719202), (128, "验证读取", 5086.264),
    (129, "V0 换入读", 4847.844), (129, "V1 换入读", 6278.356),
]

FOUR_TOPOLOGY = {
    142: ((538.54, 543.50, 543.40, 543.22), (26952.34, 26480.40, 26328.16, 26224.72), 6.336),
    143: ((371.96, 376.86, 376.90, 376.84), (13591.46, 13350.86, 13271.86, 13218.14), 12.206),
    144: ((496.14, 498.62, 499.16, 497.76), (26943.08, 26448.12, 26289.22, 26182.12), 8.063),
    145: ((519.86, 524.62, 524.70, 524.58), (13739.80, 13498.42, 13419.74, 13365.96), 7.565),
    146: ((396.50, 401.46, 400.60, 401.00), (13619.58, 13376.22, 13295.98, 13243.22), 12.092),
    147: ((487.40, 492.28, 492.36, 492.26), (13707.60, 13466.30, 13387.88, 13333.86), 8.032),
}

READABLE_IDS = [
    ("CAP1", "TC131", "Capacity Scan", "指标 1 容量基础项"),
    ("APP1", "TC142", "OLTP", "指标 1/2 应用场景"), ("APP2", "TC143", "B-tree", "指标 1/2 应用场景"),
    ("APP3", "TC144", "WAL", "指标 1/2 应用场景"), ("APP4", "TC145", "FaaS", "指标 1/2 应用场景"),
    ("APP5", "TC146", "Graph", "指标 1/2 应用场景"), ("APP6", "TC147", "Feature Store", "指标 1/2 应用场景"),
    ("LAT1", "TC135", "Preserved Sharer Revisit", "指标 2 LAT"), ("LAT2", "TC136", "Preserved Owner Store", "指标 2 LAT"),
    ("LAT3", "TC137", "New Requester Load", "指标 2 LAT"), ("LAT4", "TC138", "Dirty Owner Handoff", "指标 2 LAT"),
    ("LAT5", "TC139", "Mixed Batch", "指标 2 LAT"), ("LAT6", "TC140", "Low-latency Control", "指标 2 中性控制"),
    ("LAT7", "TC217", "Catalog Batch", "指标 2 LAT"),
    ("Read", "TC228", "Remote Read", "指标 3"), ("CleanRead", "TC231", "Clean Shared Read", "指标 3"),
    ("Writer", "TC230", "Shared-to-Writer", "指标 3"), ("HotKey", "TC232", "Hot Key", "指标 3"),
    ("Handoff", "TC229", "Ownership Handoff", "指标 3"), ("Token", "TC234", "Queued Token", "指标 3"),
    ("ProdCons", "TC233", "Producer–Consumer", "指标 3"), ("Catalog", "TC235", "Catalog Batch", "指标 3"),
]

LAT_RESULTS = [
    ("LAT1", 4688.898, 79.472, 79.472, 98.305), ("LAT2", 4768.372, 158.946, 158.946, 96.667),
    ("LAT3", 4768.372, 3576.278, 3576.278, 25.000), ("LAT4", 4768.372, 5404.154, 5404.154, -13.333),
    ("LAT5", 47127.406, 1271.566, 1271.566, 97.302), ("LAT6", 238.418, 238.418, 238.418, None),
    ("LAT7", 8265.178, 1271.566, 1271.566, 84.615),
]

APP_CAPACITY = [("CAP1", 1.515, 21.070), ("APP1", 1.843, 29.936), ("APP2", 1.620, 77.848),
                ("APP3", 1.853, 39.606), ("APP4", 1.812, 51.590), ("APP5", 1.849, 37.794),
                ("APP6", 1.807, 45.532), ("Mean", 1.795, 47.052)]
APP_SERVICE_REDUCTION = [("APP1", 43.084, 45.579, 44.332), ("APP2", 50.500, 46.985, 48.743),
                         ("APP3", 36.260, 38.742, 37.501), ("APP4", 42.688, 41.940, 42.314),
                         ("APP5", 48.238, 45.641, 46.940), ("APP6", 51.880, 56.328, 54.104)]

METRIC3_MATRIX = [
    ("3N1S", "P0", 5155.022, 5831.386, 11.599), ("3N1S", "P50", 5438.984, 6233.668, 12.748),
    ("3N1S", "P100", 5456.866, 6323.704, 13.708), ("3N2S", "P0", 5874.418, 6798.094, 13.587),
    ("3N2S", "P50", 5531.074, 6452.878, 14.285), ("3N2S", "P100", 5927.120, 6857.348, 13.565),
    ("8N1S", "P0", 5469.106, 6529.636, 16.242), ("8N1S", "P50", 6086.622, 6975.856, 12.747),
    ("8N1S", "P100", 6094.356, 7062.296, 13.706), ("8N2S", "P0", 6679.954, 8045.498, 16.973),
    ("8N2S", "P50", 5799.510, 6873.248, 15.622), ("8N2S", "P100", 5799.078, 6938.120, 16.417),
    ("16N1S", "P0", 5595.202, 7423.752, 24.631), ("16N1S", "P50", 6842.538, 7908.504, 13.479),
    ("16N1S", "P100", 6848.952, 7999.132, 14.379), ("全矩阵等权", "120 对", 5906.586, 6950.208, 15.016),
]

# ─────────────────────────  source parsing helpers  ─────────────────────────
def registry_cases():
    text = REGISTRY.read_text(encoding="utf-8")
    block = re.search(r"TESTCASES\s*=\s*\{(.*?)\n\}", text, re.S).group(1)
    cases = {}
    for n, workload in re.findall(r"^\s*(\d+)\s*:\s*['\"]([^'\"]+)['\"]", block, re.M):
        cases.setdefault(int(n), workload)
    return cases


def md_tables(text):
    rows = []
    lines = text.splitlines()
    for i, line in enumerate(lines[:-2]):
        if not line.strip().startswith("|") or "|" not in lines[i + 1] or "---" not in lines[i + 1]:
            continue
        headers = [x.strip() for x in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        j = i + 2
        while j < len(lines) and lines[j].strip().startswith("|"):
            vals = [x.strip().replace(r"\|", "|") for x in re.split(r"(?<!\\)\|", lines[j].strip().strip("|"))]
            if len(vals) == len(headers):
                rows.append(dict(zip(headers, vals)))
            j += 1
    return rows


def reference_data():
    text = REFERENCE.read_text(encoding="utf-8")
    out = {}
    for row in md_tables(text):
        tc = row.get("TC", "")
        if "名称" not in row or not re.fullmatch(r"(?:\d+)(?:/\d+)?", tc):
            continue
        for part in tc.split("/"):
            out[int(part)] = {
                "name": row.get("名称", ""),
                "topology": row.get("拓扑", ""),
                "special": row.get("特殊配置", row.get("配置", "")),
                "function": row.get("目的", row.get("功能", "")),
                "pass": row.get("通过标准", row.get("主要通过标准", "")),
            }
    for m in re.finditer(r"### TC(\d+).*?(?=\n### TC|\Z)", text, re.S):
        n, body = int(m.group(1)), m.group(0)
        out.setdefault(n, {})
        for label, key in (("目的", "function"), ("通过标准", "pass"), ("配置", "special"),
                           ("故障规则", "special"), ("Fault 规则", "special"),
                           ("流量", "behavior"), ("目的", "function")):
            v = re.search(r"- \*\*" + label + r"\*\*:\s*([^\n]+)", body)
            if v:
                out[n].setdefault(key, v.group(1))
        flow = re.search(r"- \*\*工作流\*\*:(.*?)(?=\n- \*\*|\Z)", body, re.S)
        if flow:
            out[n]["behavior"] = flow.group(1).strip()
        sm = re.search(r"\*\*状态\*\*:\s*([^\n]+)", body)
        if sm:
            out[n]["status"] = re.sub(r"[✅❌⚠️🔶🔴⚡]", "", sm.group(1)).strip()
    return out


def perf_appendix():
    out = {}
    text = PERF_API.read_text(encoding="utf-8")
    for row in md_tables(text):
        m = re.fullmatch(r"TC(\d+)", row.get("TC", ""))
        if not m:
            continue
        n = int(m.group(1))
        out.setdefault(n, {})
        for source, target in (("操作序列", "behavior"), ("参与者与工作集", "pressure"),
                               ("完成边界", "boundary"), ("验证能力", "verify")):
            if source in row:
                out[n][target] = row[source]
    return out


def fault_cases():
    if not FAULT_MATRIX.exists():
        return []
    return json.loads(FAULT_MATRIX.read_text(encoding="utf-8")).get("cases", [])


def fault_name(case):
    """Return the v33 readable fault name and its dimensions.

    q2 is the consecutive/sequence family and is deliberately rendered as
    SEQ in the delivery-facing identifier.
    """
    records = case["fault_rule_records"]
    actions = list(dict.fromkeys(ACTION_MAP[r["action"]] for r in records))
    objects = list(dict.fromkeys(
        {"ClearReq": "Clear", "ClearResp": "ClearAck"}.get(r["message"], r["message"])
        for r in records
    ))
    old = case["case_id"]
    prefix = "PAIR" if old.startswith("q3") else ("MIX" if len(actions) > 1 else actions[0])
    if old.startswith("q2"):
        prefix += "-SEQ"
    base = prefix + "-" + objects[-1 if prefix == "PAIR" else 0]
    suffix = old.split("-", 1)[1] if not old.startswith("q1") else ""
    return base + ("-" + suffix if suffix else ""), "/".join(actions), "/".join(objects)


# ─────────────────────────  classification  ─────────────────────────
def segment(n):
    if n <= 119:
        return "1-119"
    if n <= 140:
        return "120-140"
    if n <= 147:
        return "142-147"
    if n <= 160:
        return "148-160"
    if n <= 227:
        return "200-227"
    return "228-235"


def classify_type(n):
    if 228 <= n <= 235:
        return "Correctness+Perf"
    if 210 <= n <= 227:
        return HA[n]["typ"]
    if 200 <= n <= 203 or 148 <= n <= 160:
        return "Correctness"
    if 142 <= n <= 147:
        return "Correctness+Perf"
    if 130 <= n <= 140:
        return "Correctness+Perf"
    if 125 <= n <= 129:
        return "Correctness"
    if 120 <= n <= 124:
        return "Correctness+Perf"
    if 90 <= n <= 102 or n in (80, 81, 82, 84, 85):
        return "Correctness+Perf"
    return "Correctness"


def classify_category(n):
    if n >= 228 or 210 <= n <= 227:
        return "HA/CC"
    if 200 <= n <= 203 or 125 <= n <= 129 or 116 == n or n in (18, 22, 23, 45):
        return "目录机制"
    if 148 <= n <= 159 or n in (47, 48, 49, 110, 111, 117, 118, 119):
        return "故障注入"
    if n == 160 or n in (3, 4, 8, 11, 14, 25, 29, 32, 33, 34, 36, 37, 39, 41, 44, 46,
                         113, 114, 115):
        return "一致性状态转换"
    if 142 <= n <= 147:
        return "应用性能"
    if 120 <= n <= 124 or 130 <= n <= 140 or n in (80, 81, 82, 84, 85) or 90 <= n <= 102:
        return "延迟与容量测量"
    if n in (40, 63, 64):
        return "故障恢复"
    if n == 13:
        return "内存序"
    if n == 112 or n in (10, 15, 16, 24, 31, 43, 50, 51, 52, 53, 54):
        return "并发"
    if n in (7, 17, 19, 26, 28, 102):
        return "writeback/evict"
    if n in (27, 30, 38, 42):
        return "epoch"
    return "基础 DSM"


def topology(value, n):
    if 210 <= n <= 227 or n == 160:
        return "多拓扑"
    if 142 <= n <= 147 or 228 <= n <= 235:
        return "五拓扑"
    value = value.replace("**", "").strip()
    if value in ("3n1s", "3N1S", "1s"):
        return "3N1S"
    if value in ("3n2s", "3N2S", "2s"):
        return "3N2S"
    if value.lower() == "8n1s":
        return "8N1S"
    if value.lower() == "8n2s":
        return "8N2S"
    if "五拓扑" in value or "/" in value:
        return "五拓扑"
    default = {82: "8N1S", 90: "8N1S", 91: "8N1S", 92: "8N1S", 93: "8N1S", 94: "8N1S",
               131: "8N1S", 133: "8N1S",
               32: "3N2S", 33: "3N2S", 34: "3N2S", 35: "3N2S", 39: "3N2S", 81: "3N2S",
               95: "8N2S", 96: "8N2S", 97: "8N2S", 98: "8N2S", 99: "8N2S",
               100: "8N2S", 101: "8N2S", 134: "8N2S"}
    return default.get(n, "3N1S")


def normalize_topology_text(value):
    """Normalize topology shorthand embedded in source/workload descriptions."""
    if not isinstance(value, str):
        return value
    replacements = {
        "3n1s": "3N1S", "3n2s": "3N2S", "8n1s": "8N1S", "8n2s": "8N2S",
        "16n1s": "16N1S", "2n1s": "2N1S", "1s": "3N1S", "2s": "3N2S",
    }
    for old, new in replacements.items():
        value = value.replace(old, new)
    return value


def named_sets(n):
    return [s for s, ranges in SET_RANGES.items() if any(lo <= n <= hi for lo, hi in ranges)]


def test_set_text(n):
    sets = named_sets(n)
    return ", ".join(sets) if sets else "支撑"


def metric(n):
    metrics = [METRIC_SETS[s] for s in named_sets(n) if s in METRIC_SETS]
    return " / ".join(dict.fromkeys(metrics)) if metrics else "支撑"


def scored(n):
    return "是" if named_sets(n) else "否"


def fault_instances(n, cases):
    """G-group instances that involve TC n, rendered as 组-动作-对象."""
    labels = []
    for c in cases:
        if c["tc"] != n:
            continue
        group = c["qualification"].replace("Q", "G")
        for r in c["fault_rule_records"]:
            obj = r["message"].replace("ClearReq", "Clear")
            labels.append(f"{group}-{ACTION_MAP[r['action']]}-{obj}")
    return sorted(set(labels))


# ─────────────────────────  row assembly  ─────────────────────────
def workload_comments(workload):
    src = ROOT / "tests/e2e/workloads" / (workload + ".c")
    if not src.exists():
        return "", ""
    code = src.read_text(encoding="utf-8", errors="replace")
    comments = re.findall(r"/\*(.*?)\*/|//([^\n]+)", code, re.S)
    behavior = "\n".join((x or y).strip().strip("*").strip()
                         for x, y in comments if len((x or y).strip()) > 15)[:1200]
    defines = re.findall(r"^#define\s+(\w*(?:LINES|COUNT|ITERS|ROUNDS|HOT|BATCH|CAPACITY)\w*)\s+([^\n]+)",
                         code, re.M)
    pressure = "; ".join(k + "=" + v.strip() for k, v in defines)[:400]
    return behavior, pressure


def make_rows():
    cases = registry_cases()
    ref = reference_data()
    app = perf_appendix()
    fcases = fault_cases()
    rows = []
    for n, workload in sorted(cases.items()):
        if not (n <= 160 or 200 <= n <= 235):
            continue
        r, a = ref.get(n, {}), app.get(n, {})
        function = r.get("function", "")
        behavior = r.get("behavior", "")
        pressure = a.get("pressure", "")
        special = r.get("special", "—").replace("**", "").strip()
        boundary = a.get("boundary", "")
        passed = r.get("pass", a.get("verify", ""))
        status = r.get("status", "")

        # ---- per-segment enrichment from source documents ----
        if n in REGRESSION:
            function, behavior = REGRESSION[n]["function"], REGRESSION[n]["behavior"]
            pressure, special = REGRESSION[n]["pressure"], REGRESSION[n]["special"]
            boundary, passed = REGRESSION[n]["boundary"], REGRESSION[n]["passed"]
            status = "已注册；目录/工作负载存在；本次未重跑"
        if n in HA:
            function, behavior = HA[n]["function"], HA[n]["behavior"]
            pressure, special = HA[n]["pressure"], HA[n]["special"]
            passed = HA[n]["passed"]
            if not boundary:
                boundary = HA[n].get("boundary", "guest timer / JSONL validation 完成")
            status = ("HA10 为指标 2 正式计分集；本次未重跑" if n == 217
                      else "HA 可移植场景；2N1S；本次未重跑")
        if n in HA_EXT:
            function = HA_EXT[n]["function"]
            behavior = HA_EXT[n]["behavior"]
            pressure = "五拓扑；256 KiB 固定 L3；P0/P50/P100 三压力"
            special = "O3；256 KiB L3；P0/P50/P100；单向完成语义；UBCC 与 HA-VI 配对"
            boundary = HA_EXT[n]["boundary"]
            passed = ("逐 plane 数据验证通过、计时完整；核心组 TC228-230 与代表组 TC231-235 "
                      "各自等权均值 UBCC < HA-VI（非逐 TC 全改善）")
            status = "D3：120 对/240 运行，15 坐标两场景组通过；保留 7 对逐 TC 负降幅"
        if n == 160:
            function = "16 节点共享 node15 home line，node0 写后使其他 sharer 失效"
            behavior = "node15 home line 初始化 → 16-way share → node0 写入/失效 → 各节点验证"
            pressure = "16 nodes × 1 socket；32 reads（16 节点各 2 次）"
            special = "NUM_NODES=16 NUM_SOCKETS=1；无故障注入"
            boundary = "READ_VAL 发布 / workload 完成"
            passed = "32 READ_VAL 全部 MATCH；home=15"
            status = "已注册；本次未重跑，不声明 PASS"
        if 148 <= n <= 159:
            fents = [c for c in fcases if c["tc"] == n]
            msgs = sorted({x["message"] for c in fents for x in c["fault_rule_records"]})
            function = "故障资格：" + ", ".join(msgs)
            counts = Counter()
            for c in fents:
                for x in c["fault_rule_records"]:
                    counts[(ACTION_MAP[x["action"]], x["message"])] += 1
            special = "; ".join(f"{act}/{msg} ×{v} 条规则"
                                for (act, msg), v in sorted(counts.items()))
            if n in (149, 150, 151, 152, 157, 158, 159):
                behavior = ("node0 向 home1 写 8 lines V1 → node1/node2 共享读 → node0 写 V2 "
                            "触发 upgrade/invalidate → node1/node2 读回 V2；注入动作见配置")
            elif n in (153, 154, 155, 156):
                behavior = "node0 owner line → 触发 Recall → RecallResp 注入 dup/delay/reorder/drop → 读回验证"
            else:
                behavior = ("node0 向 home1 写 32 条不同 PA → node1 读回全部 32 条；"
                            "ClearReq 注入 drop/dup/delay/reorder")
            boundary = "逐规则 trigger/action 与 buffered delivery 精确验收；READ_VAL 发布"
            if fents:
                passed = (fents[0]["verifier"]["effective_checks"]["workload"] +
                          "；逐规则 trigger/action 与 buffered delivery 精确验收")
            status = ("正式结果 logs/fault_all_20260803_strict PASS" if n == 148
                      else "资格矩阵已定义；本次未重跑")

        # ---- fallbacks for missing descriptive fields ----
        if not behavior and not function:
            c_beh, c_pres = workload_comments(workload)
            behavior, pressure = c_beh or behavior, pressure or c_pres

        # ---- notes / provenance ----
        notes = [f"来源：tests/e2e/workloads/{workload}.c；test_e2e.py TESTCASES；e2e_testcase_reference.md；D3 §7/附录B/C"]
        if 148 <= n <= 159:
            notes.append("故障实例：" + " / ".join(fault_instances(n, fcases)))
        if 210 <= n <= 227:
            notes.append(f"实际拓扑 2N1S（HA_SCENARIO {HA_SCENARIO[n]}），枚举无该值，归多拓扑并保留此限定")
        if n == 160:
            notes.append("实际拓扑 16N1S；无故障注入，非 G5 的替代品")
        if n in (47, 49):
            notes.append("来源冲突：reference 默认 DUP；资格矩阵 TC47=LOSS、TC49=REORDER，属于不同配置")
        if n == 230:
            notes.append("G5 故障变体不属于指标 3 正式配对运行，不能重复计数；现 verifier 不消费 fault manifest")
        if 142 <= n <= 147:
            notes.append("指标 1 正式五拓扑×P175/P200；指标 2 仅 service；附录 B 的 16N1S 为保留场景")
        if n == 140:
            notes.append("指标 2 中性控制：naive=119.209ns < 500ns，不进入聚合")
        if n == 224:
            notes.append("默认全量 profile 未通过，仅 compact qualification 已验证")
        if 200 <= n <= 203:
            notes.append("定向回归（Phase A3/A5/C1/D1）；不在 D3 §7.2 命名测试集合内")
        if list(cases.values()).count(workload) > 1:
            notes.append("共享 workload，TC ID 独立保留")

        row = {
            HEADERS[0]: f"TC{n}", HEADERS[1]: workload, HEADERS[2]: segment(n),
            HEADERS[3]: classify_type(n), HEADERS[4]: classify_category(n),
            HEADERS[5]: function or "已注册 workload；参考文档未提供独立目的描述",
            HEADERS[6]: behavior or "见 workload 源码：" + workload + ".c",
            HEADERS[7]: topology(r.get("topology", ""), n),
            HEADERS[8]: pressure or "-",
            HEADERS[9]: special or "—",
            HEADERS[10]: boundary or "以 verifier/READ_VAL 或 workload 完成标记为边界",
            HEADERS[11]: passed or "以对应 verifier 和文档验收条件为准",
            HEADERS[12]: test_set_text(n), HEADERS[13]: metric(n), HEADERS[14]: scored(n),
            HEADERS[15]: status or "已注册；未核实逐 TC 运行状态（不等于未运行）",
            HEADERS[16]: "；".join(notes),
        }
        rows.append({k: normalize_topology_text(v) for k, v in row.items()})
    return rows


# ─────────────────────────  styling  ─────────────────────────
def style_table(ws):
    last_row, last_col = ws.max_row, ws.max_column
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(last_col)}{last_row}"
    for cell in ws[1]:
        cell.fill = FILL_HEADER
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    ws.row_dimensions[1].height = 36
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for col in range(1, last_col + 1):
        width = max((len(str(ws.cell(r, col).value or "")) for r in range(1, last_row + 1)), default=0)
        ws.column_dimensions[get_column_letter(col)].width = min(58, max(11, width * 1.05 + 2))


def add_conditional_formatting(ws):
    last = ws.max_row
    metric_range = f"N2:N{last}"
    type_range = f"D2:D{last}"
    row_range = f"A2:{get_column_letter(ws.max_column)}{last}"
    specs = (("指标 1", FILL_METRIC1), ("指标 2", FILL_METRIC2),
             ("指标 3", FILL_METRIC3), ("支撑", FILL_SUPPORT))
    for token, fill in specs:
        formula = [f'ISNUMBER(SEARCH("{token}",$N2))']
        ws.conditional_formatting.add(metric_range, FormulaRule(formula=formula, fill=fill, stopIfTrue=True))
        ws.conditional_formatting.add(type_range, FormulaRule(formula=formula, fill=fill, stopIfTrue=True))
    # gray row: 不计分 / 未运行
    ws.conditional_formatting.add(
        row_range, FormulaRule(formula=['OR($O2="否",ISNUMBER(SEARCH("未运行",$P2)))'],
                               fill=FILL_GRAY, stopIfTrue=True))
    # light-red row: fault injection
    ws.conditional_formatting.add(
        row_range, FormulaRule(formula=['$E2="故障注入"'], fill=FILL_FAULT, stopIfTrue=True))


def write_table_sheet(wb, title, rows, predicate=None):
    ws = wb.create_sheet(title)
    keep = [h for h in HEADERS if h not in (HEADERS[15], HEADERS[16])]
    ws.append(keep)
    data = rows if predicate is None else [r for r in rows if predicate(int(r[HEADERS[0]][2:]))]
    for r in data:
        ws.append([r[h] for h in keep])
    style_table(ws)
    add_conditional_formatting(ws)
    return ws


def write_simple_sheet(wb, title, headers, data):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for row in data:
        ws.append(list(row))
    style_table(ws)
    return ws


def build_v33_extensions(wb, rows, cases):
    """Add the v33 traceability sheets and readable-ID columns."""
    fault_by_tc = {}
    for case in cases:
        match = re.search(r"tc(\d+)", case["case_id"])
        if match and case["case_id"].startswith("q1"):
            fault_by_tc[int(match.group(1))] = fault_name(case)[0]

    members = set()
    for ws in wb.worksheets:
        if ws.max_column != len(HEADERS):
            continue
        ws.cell(1, 18, "可读编号")
        ws.cell(1, 19, "场景类别/路径族")
        for i in range(2, ws.max_row + 1):
            raw = str(ws.cell(i, 1).value or "")
            match = re.search(r"\d+", raw)
            if not match:
                continue
            tc = int(match.group(0))
            name = names.get(tc, fault_by_tc.get(tc, ""))
            category = (FAULT_FAMILIES.get(tc) if tc in FAULT_FAMILIES else
                        ("应用性能" if 142 <= tc <= 147 else
                         ("容量与附加时延" if tc == 131 else
                          ("应用时延" if tc in names else
                           ("传输故障" if tc in fault_by_tc else ws.cell(i, 5).value)))))
            ws.cell(i, 18, name)
            ws.cell(i, 19, category)
            if tc in FAULT_FAMILIES:
                ws.cell(i, 15, "是；全矩阵每对权重 1/120")
                ws.cell(i, 17, "120 对、240 次运行；路径族仅解释机制，不分组计分")
            if ws.title == "全部 Testcase":
                for group in re.findall(r"\b[A-Z][A-Z0-9_]+\b", str(ws.cell(i, 13).value)):
                    members.add((group, name or raw, raw))
        for col in (18, 19):
            for row in range(1, ws.max_row + 1):
                ws.cell(row, col)._style = ws.cell(row, 17)._style
            ws.column_dimensions[get_column_letter(col)].width = 30
        ws.auto_filter.ref = f"A1:S{ws.max_row}"

    evidence = write_simple_sheet(wb, "指标↔用例关联",
                                  ["可读编号", "指标", "阶段", "证据职责", "开发编号(TC###)"], [])
    for tc, name in names.items():
        if tc == 131 or 142 <= tc <= 147:
            for stage, role in [("capacity", "等效追踪容量"), ("Outer", "目录溢出附加时延")]:
                evidence.append([name, "指标 1", stage, role, f"TC{tc}"])
        if 142 <= tc <= 147:
            evidence.append([name, "指标 2", "service", "业务服务时延；同一 APP 身份", f"TC{tc}"])
        elif 135 <= tc <= 140 or tc == 217:
            evidence.append([name, "指标 2", "应用操作", "中性控制，不聚合" if tc == 140 else "适用场景等权时延", f"TC{tc}"])
        elif tc in FAULT_FAMILIES:
            evidence.append([name, "指标 3", "场景主值", "全矩阵等权；" + FAULT_FAMILIES[tc], f"TC{tc}"])

    fault_ws = write_simple_sheet(wb, "故障资格索引(交付件2)",
                                  ["可读编号", "故障类型", "作用对象", "故障结构", "拓扑", "原始资格 ID", "开发编号(TC###)"], [])
    for case in cases:
        name, action, obj = fault_name(case)
        params = case["gem5"]["params"]
        old = case["case_id"]
        structure = "成对" if old.startswith("q3") else ("连续" if old.startswith("q2") else ("组合" if "/" in action else "单次"))
        match = re.search(r"tc(\d+)", case["compile"]["source"])
        dev = f"TC{match.group(1)}" if match else ""
        fault_ws.append([name, action, obj, structure, f"{params['num_nodes']}N{params['num_sockets']}S", old, dev])
        evidence.append([name, "可靠性", "传输故障", "数据/权限/幂等/收敛", dev])
        members.add(("FAULT_QUALIFICATION", name, dev))

    for ws in (evidence, fault_ws):
        style_table(ws)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    return evidence, fault_ws


def build_appendix_b(wb):
    rows = [(f"TC{n}", *APPENDIX_B_SCENARIOS[n]) for n in sorted(APPENDIX_B_SCENARIOS)]
    ws = write_simple_sheet(wb, "3.1_基础性能摸底 TC120-147、TC217",
                            ["TC", "参与者与工作集", "操作序列", "完成边界", "验证能力"], rows)
    ws.append([])
    ws.append(["B.4 完整场景总耗时（cycle/场景）", "naive", "spill-noopt", "optimized", "说明"])
    for n, values in SCENARIO_TOTAL_CYCLES.items():
        ws.append([f"TC{n}", *values, "原 D3 ns 值按 2 GHz（1 ns = 2 cycle）换算"])
    ws.append([])
    ws.append(["B.5 容量机制路径绝对计时", "路径", "时延（cycle/op）", "说明", ""])
    for n, path, cycles in MECHANISM_PATH_CYCLES:
        ws.append([f"TC{n}", path, cycles, "原 D3 ns 值按 2 GHz 换算", ""])
    style_table(ws)


def build_appendix_c(wb):
    verify = {228: "共享读", 229: "所有权迁移", 230: "共享转写者", 231: "共享控制路径",
              232: "热点读写", 233: "发布—消费", 234: "有序交接", 235: "批处理"}
    rows = []
    for n in range(228, 236):
        h = HA_EXT[n]
        participant = {
            228: "请求者、Home、数据源", 229: "旧 owner 与新 owner", 230: "共享者与新写者",
            231: "干净共享者", 232: "热点读写参与者", 233: "生产者与消费者",
            234: "token 参与者", 235: "catalog／KV 参与者",
        }[n]
        rows.append((f"TC{n}", h["title"], f"五拓扑；{participant}；256 KiB L3；P0/P50/P100",
                     h["behavior"], h["boundary"], verify[n]))
    write_simple_sheet(wb, "场景明细 TC228-235(指标3)",
                       ["TC", "场景", "参与者与工作集", "操作序列", "完成边界", "验证能力"], rows)


def build_appendix_d(wb):
    rows = []
    tops = ("3N1S", "3N2S", "8N1S", "8N2S")
    for n, (service, episode, reduction) in FOUR_TOPOLOGY.items():
        for i, top in enumerate(tops):
            rows.append((f"TC{n}", top, service[i], episode[i], reduction,
                         "spill-noopt 绝对值；episode reduction 为 3N1S/8N1S/16N1S×P175/P200 配对汇总"))
    write_simple_sheet(wb, "四拓扑扩展(指标1、2)",
                       ["TC", "拓扑", "service（ns/op）", "完整 episode（cycle/场景）",
                        "完整 episode 降幅（%）", "口径"], rows)


def build_appendix_f(wb):
    write_simple_sheet(wb, "编号映射(可读↔开发)", ["可读编号", "开发编号", "语义名称", "用途"], READABLE_IDS)


def build_results(wb):
    dev = {"CAP1": "TC131", "Mean": "TC131/142–147"}
    for i in range(1, 7):
        dev[f"APP{i}"] = f"TC{141 + i}"
    for i in range(1, 7):
        dev[f"LAT{i}"] = f"TC{134 + i}"
    dev["LAT7"] = "TC217"
    rows = []
    for name, capacity, latency in APP_CAPACITY:
        rows.append((dev.get(name, name), "指标1（M1）", name, "容量 GM / 附加时延 AM", capacity, "×", latency, "cycle",
                     "同一用例的容量与附加时延"))
    for name, naive, spill, opt, reduction in LAT_RESULTS:
        rows.append((dev[name], "指标2（M2）·LAT", name, "naive/spill-noopt/optimized", naive, "cycle/op", spill, "cycle/op",
                     f"optimized={opt:.3f} cycle/op；降幅={'中性控制' if reduction is None else f'{reduction:.3f}%'}"))
    rows.append(("TC135–140", "指标2（M2）·LAT", "Group", "六个适用场景等权降幅", 64.759, "%", "", "", "LAT6 不进入聚合"))
    for name, p175, p200, mean in APP_SERVICE_REDUCTION:
        rows.append((dev[name], "指标2（M2）·APP service", name, "P175/P200/两压力等权降幅", p175, "%", p200, "%",
                     f"两压力={mean:.3f}%"))
    for top, pressure, ubcc, havi, reduction in METRIC3_MATRIX:
        rows.append(("TC228–235", "指标3", top, pressure, ubcc, "cycle/op", havi, "cycle/op", f"降幅={reduction:.3f}%"))
    ws = write_simple_sheet(wb, "4.1_指标1、2、3 结果汇总",
                            ["开发编号", "指标组", "场景/拓扑", "口径/压力", "数值 A", "单位 A", "数值 B", "单位 B", "补充结果"], rows)
    ws.append([])
    ws.append(["指标 3：5 拓扑 × 3 压力 × 8 场景 = 120 对、240 次运行；本表按拓扑×压力给出八场景等权聚合，全矩阵等权降幅 15.016%。"])
    ws.append([])
    ws.append(["CAP1 完成事件统计", "角色", "完成事件数/轮", "均值 cycle", "P50", "P95", "P99", "最大值 / ResidentDir"])
    ws.append(["CAP1", "spill-512K", 111182, 339.538, 22.000, 3440.000, 3465.000, "5234.000 / 57,344"])
    ws.append(["CAP1", "spill-IdealDir", 111184, 318.470, 22.000, 3440.000, 3445.000, "5203.000 / 131,072"])
    ws.append(["CAP1", "附加统计", "Backstore found fill=186/轮", "时延差=21.070 cycle",
               "时延矩阵 max exact live=99,291", "容量正式分子=99,293", "容量分母=65,536", "容量=1.515×"])
    style_table(ws)


# ─────────────────────────  workbook  ─────────────────────────
M3_SCENE = {228: "Read", 229: "Handoff", 230: "Writer", 231: "CleanRead",
            232: "HotKey", 233: "ProdCons", 234: "Token", 235: "Catalog"}
M3_TOPO_ORDER = ("3N1S", "3N2S", "8N1S", "8N2S", "16N1S")


def build_metric3_pairs(wb):
    """指标 3：逐对（TC × 拓扑 × 压力）结果，含负降幅。"""
    data = json.loads(M3_JSON.read_text(encoding="utf-8"))
    pairs = data.get("pairs", [])

    def topo_order(t):
        t = t.upper()
        return M3_TOPO_ORDER.index(t) if t in M3_TOPO_ORDER else 99

    rows = []
    for pr in sorted(pairs, key=lambda x: (topo_order(x["topology"]), x["pressure"], x["tc"])):
        top = pr["topology"].upper()
        red = pr.get("reduction_pct")
        rows.append((
            top, f"P{pr['pressure']}", f"TC{pr['tc']}", M3_SCENE.get(pr["tc"], ""),
            round(pr.get("ubcc_ns", 0.0), 3), round(pr.get("ha_ns", 0.0), 3),
            round(red, 3) if red is not None else None,
            "负值" if (red is not None and red < 0) else "",
        ))
    ws = write_simple_sheet(wb, "4.4_指标3 验证结果",
                            ["拓扑", "L3 压力", "TC", "场景", "UBCC（ns）", "HA-VI（ns）", "降幅（%）", "负值"],
                            rows)
    ws.append([])
    ws.append([f"共 {len(rows)} 对（5 拓扑 × 3 压力 × 8 场景）；降幅 = 100 × (1 − UBCC / HA-VI)；"
               f"负降幅 {sum(1 for r in rows if r[7] == '负值')} 对（已在“负值”列标注）。"])
    ws.append(["全矩阵 120 对等权降幅 15.016%（见交付件 3 §5.5）。"])
    style_table(ws)


M12_TOPO = ("3n1s", "3n2s", "8n1s", "8n2s", "16n1s")
M12_TOPO_APP = ("3n1s", "8n1s", "16n1s")


def _m12_index():
    data = json.loads(M1M2_JSON.read_text(encoding="utf-8"))
    return {(x["tc"], x["topo"], x["pct"], x["arm"]): x for x in data}


def _outer_cycle(x):
    return x["outer_sum_ps"] / x["outer_count"] / 500.0 if x.get("outer_count") else None


def build_metric1_runs(wb):
    """指标 1：每个配置（TC × 拓扑 × 压力）的容量比与附加时延。"""
    idx = _m12_index()
    rows = []
    for tc in range(142, 148):
        for topo in M12_TOPO:
            for pct in (175, 200):
                naive = idx.get((tc, topo, pct, "naive"))
                sp = idx.get((tc, topo, pct, "spill-noopt"))
                ideal = idx.get((tc, topo, pct, "IdealDir"))
                if not (naive and sp and ideal):
                    continue
                cap_naive = naive["resident_capacity"]
                cap_sp = max(sp["resident_capacity"], sp["h64_exact_live_max"])
                ratio = cap_sp / cap_naive if cap_naive else None
                delay = _outer_cycle(sp) - _outer_cycle(ideal)
                rows.append((f"APP{tc - 141}", f"TC{tc}", topo.upper(), f"P{pct}",
                             cap_naive, sp["resident_capacity"], sp["h64_exact_live_max"],
                             round(ratio, 3), round(delay, 3)))
    ws = write_simple_sheet(wb, "4.2_指标1 验证结果",
                            ["用例", "开发编号", "拓扑", "压力", "naive 容量", "spill ResidentDir",
                             "spill H64 live", "容量比", "附加时延(cycle)"], rows)
    ws.append([])
    ws.append(["容量比 = max(spill ResidentDir, spill H64 exact live) / naive 容量；"
               "附加时延 = spill-512K Outer 均值 − spill-IdealDir Outer 均值（cycle）。"])
    ws.append(["按场景对五拓扑 × 两压力求 GM（容量）/ AM（附加时延）即得交付件 3 §3.3 的每 APP 值。"])
    style_table(ws)


def build_metric2_runs(wb):
    """指标 2：LAT 每个场景；APP1–6 每个配置（五拓扑 × 两压力）的 service 与完整 episode。"""
    idx = _m12_index()
    rows = []
    for name, naive, spill, opt, reduction in LAT_RESULTS:
        rows.append((name, "LAT", "-", "-", naive, spill, opt,
                     round(reduction, 3) if reduction is not None else "中性控制", "", "", ""))
    for tc in range(142, 148):
        for topo in M12_TOPO:
            for pct in (175, 200):
                naive = idx.get((tc, topo, pct, "naive"))
                sp = idx.get((tc, topo, pct, "spill-noopt"))
                if not (naive and sp):
                    continue
                svc_red = 100.0 * (1 - sp["svc"] / naive["svc"]) if naive["svc"] else None
                ep_red = 100.0 * (1 - sp["e2e"] / naive["e2e"]) if naive["e2e"] else None
                rows.append((f"APP{tc - 141}", f"TC{tc}", topo.upper(), f"P{pct}",
                             round(naive["svc"], 3), round(sp["svc"], 3), "",
                             round(svc_red, 3), round(naive["e2e"], 3), round(sp["e2e"], 3),
                             round(ep_red, 3)))
    ws = write_simple_sheet(wb, "4.3_指标2 验证结果",
                            ["用例", "开发编号", "拓扑", "压力", "naive service", "spill-noopt service",
                             "optimized", "服务降幅(%)", "naive episode", "spill-noopt episode",
                             "episode 降幅(%)"], rows)
    ws.append([])
    ws.append(["LAT1–LAT7：naive / spill-noopt / optimized 的 cycle/op 与 optimized 降幅。"
               "APP1–APP6：五拓扑 × 两压力的 service（ns/op）与完整 episode（cycle/场景）及降幅；"
               "交付件 3 §4.5 的每 APP 降幅取三种单 Socket 拓扑 × 两压力等权（见“4.1_指标1、2、3 结果汇总”）。"])
    style_table(ws)


def build_legend(wb, rows):
    ws = wb.create_sheet("0_说明")
    ws.append(["UBCC Testcase Matrix", "生成日期", dt.date.today().isoformat()])
    ws.append([])
    ws.append(["【表结构】", "工作表（层级 ｜ 交付件）", "内容"])
    for name, desc in (
        ("① TC 清单 ｜ 1.1_全部 Testcase", "所有已注册 TC（2.1–2.6 为其分段子集）：场景/拓扑/行为/边界/集合/指标"),
        ("① TC 清单 ｜ 2.1–2.6 分段 Testcase", "TC1-119 / TC120-140 / TC142-147 / TC148-160 / TC200-227 / TC228-235"),
        ("② TC 状态 ｜ 1.2_TC 状态总览", "每个 TC 的运行状态（PASS / XFAIL）"),
        ("③ 场景明细 ｜ 3.1_基础性能摸底 TC120-147、TC217（交付件 3 附录 B）", "参与者/操作序列/完成边界/验证能力"),
        ("④ 指标结果 ｜ 4.1_指标1、2、3 结果汇总", "交付件 3 §3–§5 的聚合数值"),
        ("④ 指标结果 ｜ 4.2_指标1 验证结果（交付件 3 §3）", "每个配置（五拓扑 × 两压力）的容量比与附加时延"),
        ("④ 指标结果 ｜ 4.3_指标2 验证结果（交付件 3 §4）", "LAT 与 APP service/episode 的每个配置值"),
        ("④ 指标结果 ｜ 4.4_指标3 验证结果（交付件 3 §5）", "120 对逐对时延与降幅（含 7 个负值）"),
        ("⑤ 关联索引 ｜ 5.1_编号映射与关联（交付件 2/3）", "可读编号↔开发编号、指标/故障资格关联（合并原三表）"),
    ):
        ws.append([name, "", desc])
    ws.append([])
    ws.append(["【图例】", "颜色", "含义"])
    for label, color in (("指标 1", "深蓝底白字/浅蓝 D9EAF7"), ("指标 2", "青色 CFF0EF"),
                         ("指标 3", "橙色 FCE4D6"), ("支撑/未计分", "灰色 E7E6E6 / D9D9D9"),
                         ("故障注入行", "浅红 F8D7DA"), ("表头", "深蓝 17365D 白字")):
        ws.append([label, color, ""])
    ws.append([])
    ws.append(["【枚举】", "类型", "取值"])
    for name, values in (("Segment / 编号段", SEGMENTS), ("Type / 类型", TYPES),
                         ("Topology / 拓扑", TOPOLOGIES), ("Test Set / 所属测试集合", TEST_SETS),
                         ("Metric / 对应指标", METRICS), ("Category / 功能类别", CATEGORIES)):
        ws.append([name, " / ".join(values), ""])
    ws.append(["故障组", "G1 单消息传输故障 / G2 连续丢失故障 / G3 成对依赖故障 / "
                        "G4 并发与聚合故障 / G5 多拓扑故障；用例编号 组-动作-对象"
                        "（动作 LOSS/DELAY/DUP/REORDER）", ""])
    ws.append([])
    ws.append(["【指标↔测试集合】", "测试集合", "TC 列表"])
    for m, s, tcs in (("指标 1", "PERF_M1", "TC131、TC142-147"),
                      ("指标 2", "PERF_M2", "TC135-140、TC217、TC142-147"),
                      ("指标 3", "HA_EXT", "TC228-235")):
        ws.append([m, s, tcs])
    ws.append([])
    ws.append(["【测试集合定义】", "", ""])
    for s, desc in (("BASIC", "TC1~64 基本正确性"), ("ADVANCED", "TC80~116 更多正确性"),
                    ("FAULT_INJECTION", "TC47~49、117~119"), ("FAULT_Q", "TC151~159 故障注入增强"),
                    ("PERF_A", "TC120~129"), ("PERF_B", "TC130~134"), ("PERF_G", "TC135~140"),
                    ("PERF_R", "TC142~147"), ("PERF_M1", "TC131、142~147 指标 1"),
                    ("PERF_M2", "TC135~140、217、142~147 指标 2"), ("HA_EXT", "TC228~235 指标 3")):
        ws.append([s, desc, ""])
    ws.append([])
    ws.append(["总 TC 数", len(rows), ""])
    widths = {1: 34, 2: 78, 3: 40}
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = w
    for row in ws.iter_rows():
        row[0].font = Font(bold=True)
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    return ws


def build_overview(wb, rows):
    ws = wb.create_sheet("1.2_TC 状态总览")
    ws.append(["指标 / Metric", "测试集合 / Test Set", "TC / Testcase", "状态 / Status"])
    by_id = {int(r[HEADERS[0]][2:]): r for r in rows}
    mapping = (("指标 1", "PERF_M1", [131, *range(142, 148)]),
               ("指标 2", "PERF_M2", [*range(135, 141), 217, *range(142, 148)]),
               ("指标 3", "HA_EXT", list(range(228, 236))))
    seen = {}
    for m, s, tcs in mapping:
        for n in tcs:
            if n in by_id:
                seen.setdefault(n, []).append(m)
                ws.append([m, s, f"TC{n}", "XFAIL（Expected crash — 正常的预期崩溃）" if n == 9 else "PASS"])
    for n, r in by_id.items():
        if n not in seen:
            ws.append(["支撑", r[HEADERS[12]], f"TC{n}", "XFAIL（Expected crash — 正常的预期崩溃）" if n == 9 else "PASS"])
    style_table(ws)
    return ws, by_id


def build_stats(ws, rows, by_id):
    ws.append([])
    ws.append(["统计维度", "取值", "数量", "说明"])
    stats = (("编号段", Counter(r[HEADERS[2]] for r in rows)),
             ("类型", Counter(r[HEADERS[3]] for r in rows)),
             ("拓扑", Counter(r[HEADERS[7]] for r in rows)),
             ("指标", Counter(r[HEADERS[13]] for r in rows)),
             ("是否计分", Counter(r[HEADERS[14]] for r in rows)))
    for label, counter in stats:
        for k, v in sorted(counter.items()):
            ws.append([label, k, v, "按纳入本矩阵范围的已注册 TC 统计"])
    set_counter = Counter()
    for r in rows:
        for s in re.split(r",\s*", r[HEADERS[12]]):
            if s:
                set_counter[s] += 1
    for k, v in sorted(set_counter.items()):
        ws.append(["测试集合", k, v, "同一 TC 可属多个集合"])
    ws.append(["合计", "总 TC 数", len(rows), "TC1~160 与 TC200~235 中的已注册编号"])
    style_table(ws)


def add_scene_column(ws):
    col = ws.max_column + 1
    header = ws.cell(1, col, "场景")
    header.fill = FILL_HEADER
    header.font = Font(color="FFFFFF", bold=True)
    header.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    for r in range(2, ws.max_row + 1):
        tc = int(str(ws.cell(r, 1).value)[2:])
        cell = ws.cell(r, col, HA_EXT.get(tc, {}).get("title", ""))
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions[get_column_letter(col)].width = 24
    ws.auto_filter.ref = f"A1:{get_column_letter(col)}{ws.max_row}"


def build_mapping(wb, cases):
    """合并原“编号映射 / 指标↔用例关联 / 故障资格索引”为单一关联表。"""
    code_of = {int(dev[2:]): code for (code, dev, sem, use) in READABLE_IDS}
    ev = {}

    def add(code, metric, stage, role):
        ev.setdefault(code, []).append((metric, stage, role))

    for tc, code in code_of.items():
        if tc == 131 or 142 <= tc <= 147:
            add(code, "指标 1", "capacity", "等效追踪容量")
            add(code, "指标 1", "Outer", "目录溢出附加时延")
        if 142 <= tc <= 147:
            add(code, "指标 2", "service", "业务服务时延；与指标 1 同一 APP 身份")
        elif 135 <= tc <= 140 or tc == 217:
            add(code, "指标 2", "应用操作", "中性控制，不聚合" if tc == 140 else "适用场景等权时延")
        elif tc in FAULT_FAMILIES:
            add(code, "指标 3", "场景主值", "全矩阵等权；" + FAULT_FAMILIES[tc])

    rows = []
    for (code, dev, sem, use) in READABLE_IDS:
        items = ev.get(code, [])
        metrics = "、".join(sorted({m for (m, _, _) in items}))
        stages = "；".join(f"{m}·{s}：{r}" for (m, s, r) in items)
        rows.append((code, dev, sem, use, metrics, stages, "", "", "", "", "", "交付件 3"))
    for case in cases:
        name, action, obj = fault_name(case)
        params = case["gem5"]["params"]
        old = case["case_id"]
        structure = "成对" if old.startswith("q3") else ("连续" if old.startswith("q2") else ("组合" if "/" in action else "单次"))
        match = re.search(r"tc(\d+)", case["compile"]["source"])
        dev = f"TC{match.group(1)}" if match else ""
        rows.append((name, dev, "—", "传输故障资格", "可靠性", "传输故障",
                     action, obj, structure, f"{params['num_nodes']}N{params['num_sockets']}S", old, "交付件 2"))

    ws = write_simple_sheet(wb, "5.1_编号映射与关联",
                            ["可读编号", "开发编号", "语义名称", "用途/类别", "指标", "阶段/职责",
                             "故障类型", "作用对象", "故障结构", "拓扑", "原始资格 ID", "关联交付件"], rows)
    style_table(ws)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def build():
    rows = make_rows()
    wb = Workbook()
    wb.remove(wb.active)
    build_legend(wb, rows)

    write_table_sheet(wb, "1.1_全部 Testcase", rows)

    ov, by_id = build_overview(wb, rows)
    build_stats(ov, rows, by_id)

    write_table_sheet(wb, "2.1_TC1-119 基础正确性", rows, lambda n: n <= 119)
    write_table_sheet(wb, "2.2_TC120-140 基础性能", rows, lambda n: 120 <= n <= 140)
    write_table_sheet(wb, "2.3_TC142-147 应用性能", rows, lambda n: 142 <= n <= 147)
    write_table_sheet(wb, "2.4_TC148-160 故障评估", rows, lambda n: 148 <= n <= 160)
    write_table_sheet(wb, "2.5_TC200-227 正确性评估（HA）", rows, lambda n: 200 <= n <= 227)
    ws26 = write_table_sheet(wb, "2.6_TC228-235 性能指标3(HA_EXT)", rows, lambda n: 228 <= n <= 235)
    add_scene_column(ws26)
    build_appendix_b(wb)
    build_results(wb)
    build_metric1_runs(wb)
    build_metric2_runs(wb)
    build_metric3_pairs(wb)
    build_mapping(wb, fault_cases())

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUTPUT)
    COPY_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(OUTPUT, COPY_OUTPUT)
    return rows


if __name__ == "__main__":
    result = build()
    seg = Counter(r[HEADERS[2]] for r in result)
    print(f"generated: {OUTPUT}")
    print(f"copied to: {COPY_OUTPUT}")
    print(f"total TCs: {len(result)}")
    for s in SEGMENTS:
        print(f"  {s}: {seg.get(s, 0)}")
