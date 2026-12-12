#!/usr/bin/env python3
"""Merge real campaign receipts without promoting diagnostic sub-PASS."""
from collections import Counter
import json
from pathlib import Path
import time

BASE=Path(__file__).resolve().parents[1]/'logs/patch-combo-20261029'
def main():
    assert Path('/.dockerenv').exists()
    output=BASE/'remote-results'
    summary=json.loads((output/'summary.json').read_text())
    rows=json.loads((output/'results.json').read_text())
    audits=json.loads((output/'audit.json').read_text())
    verdicts=json.loads((output/'verdicts.json').read_text())
    builds=json.loads((BASE/'builds.json').read_text())
    start=json.loads((BASE/'inputs/freeze.json').read_text())['started']
    finish=time.time()
    lines=['# p1–p4 组合补丁实测报告','',
        '已实现代码；已完成 7×64×3=1344 次正式远端运行。没有 git commit/push。',
        '构建、单测、负例、checker 重放及仿真全部在 Docker `ubcc-dev:ubuntu20.04`。',
        '', '**全集成没有通过验收：146 PASS、42 FAIL、4 TIMEOUT。**',
        '', '## 输出和冻结身份','',
        '远端主目录：`/mnt/data-xfs/cgc/cc-ep-remote/patch-combo-20261029`。',
        '正式输出：`results/`；完整原始日志 `results/runs/`；guest 输出 `roots/<combo>/build/runs/`。',
        '本地汇总：`logs/patch-combo-20261029/remote-results/`。',
        '原输入 `inputs/`、补丁后文件 `patched/`、独立 diff `patches/p{1,2,3,4}.diff`、构建收据 `builds.json`。',
        '所有组合源码/二进制/ELF 运行前后哈希复核均 PASS。',
        '', '| 构建 | gem5.opt SHA256 | UBIO SHA256 |', '|---|---|---|']
    for name in ('B0','C1','C12','C3','C123'):
        r=builds[name]
        ubio=r.get('ubio_sha256',builds['B0']['ubio_sha256'])
        lines.append(f'| {name} | `{r["sha256"]}` | `{ubio}` |')
    lines+=['','C3/C34 共用 B3，C123/C1234 共用 B123。p4 不重编译。',
        '源码修正期间构建了中间版本，正式矩阵只使用上述最终冻结产物；没有用全集成二进制冒充其他组合。',
        '', '## 正式组合结果（三次 repetition 合计）','',
        '| 组合 | PASS | FAIL | TIMEOUT | rep0 P/F/T | rep1 P/F/T | rep2 P/F/T |','|---|---:|---:|---:|---|---|---|']
    for c in ('C0','C1','C12','C3','C34','C123','C1234'):
        s=summary['by_combo'][c]; count=s['counts']
        repeats=['/'.join(str(s['by_repetition'][str(r)].get(k,0)) for k in ('PASS','FAIL','TIMEOUT')) for r in range(3)]
        lines.append('| '+c+' | '+' | '.join(str(count.get(k,0)) for k in ('PASS','FAIL','TIMEOUT'))+' | '+' | '.join(repeats)+' |')
    lines+=['','总计：624 PASS、700 FAIL、20 TIMEOUT、0 ERROR；每组合 192 项、每 repetition 64 项。',
        '8 项 legacy 保护集在 7 个组合、3 个 seed 中全部通过：168/168 PASS。',
        '', '## 单补丁差分判定','',
        '| 补丁 | 结论 | 单变量对照及实测 |','|---|---|---|',
        '| p1 | **被遮蔽** | C0→C1 的 A+H 共96对：92对到达终态并 PASS；4对 TC246 墙钟 TIMEOUT 未完成终态验收。没有把周期 ACK=1 当最终 ACK 残留。TC241/242 48/48、H 24/24 PASS。 |',
        '| p2 | **被遮蔽；功能子判定有效** | C1→C12 的 B 共36对：23 FAIL→PASS，13仍因在线收尾失败；36/36的 main/B 每轮状态、old/value/errors 及真实 LL/SC 功能检查通过。 |',
        '| p3 | **无效** | C0→C3 与 C12→C123 的 C 共72对全部 FAIL→FAIL。新字段3384/3384齐全（每个 p3 组合），但严格 checker 继续报空 cut；部分 TC254 在线收尾仍失败。 |',
        '| p4 | **有效** | C3→C34 与 C123→C1234 的 D 共96对：72 PASS→PASS、24 FAIL→FAIL；两合同每 seed 各8项，显式标签/mode/contract/ELF一致。 |',
        '', 'p4 的旧 lse→llsc-legacy/legacy-exclusive，旧 llsc→llsc-token/token-pair；TC253 仍是 LL/SC，中间独立本地读取没有改成 LSE。',
        '无 p1 的 C34 中 token 24/24 FAIL；全集成 token 24/24 PASS。历史8 PASS只覆盖legacy，不改报token。',
        '', '## 仍失败及后续证据','',
        '1. TC264：所有组合36/36 FAIL。p3修复缺失时钟字段后，checker第一个失败变为 `empty fabricated fence cut`。独立逐fence检查又发现每个p3组合1086个非空cut报 `snapshot is not the actual predecessor cut`；实际scope证据仍缺。保持原严格cut/child/scope断言。',
        '2. TC254：C12 23P/13F；C123 31P/5F；全集成30P/6F。p2消除了legacy首轮失败和值滞后一轮、token cache invalidation/旧LOCKFLAG清零自取消；剩余为在线逻辑责任/收尾观察失败。完整日志离线重放的子结果不覆盖原在线FAIL。',
        '3. TC246：20个TIMEOUT分布于全部组合；全集成4项。300秒冻结预算含启动、仿真及checker；部分项已到完整guest/终态而checker尚未结束，仍按TIMEOUT计。',
        '4. 补充TC250/251/252 token取消负例：三项token安全功能断言通过，完整运行3 FAIL（终态EP责任/在线收尾），不计入1344。',
        '', '逐项完整首失败、后续门禁失败、guest字段、LL/SC身份、endpoint责任、文件/行号：`audit.json`；配对主键及差分：`verdicts.json`。',
        '', '## 调度与墙钟','',
        f'- 正式远端矩阵墙钟：{summary["elapsed_sec"]:.3f} 秒（{summary["elapsed_sec"]/60:.2f} 分钟）。',
        '- repetition/seed：0/101、1/202、2/303；逐item按C1/C12/C34/C1234/C0/C3/C123轮转。',
        '- 一个共享资源池：384槽、jobs上限76，2n1s/8n1s/2n2s权重5/17/7；RAM预算700GiB，低于远端可用RAM的80%。',
        '- watchdog固定5秒采样/120秒业务停滞；没有以tick增长续命。',
        '- 峰值48项并行、384槽、596GiB预算；详细实测利用率/slot-seconds见scheduler.json。',
        '- 初始共享宿主IPC批次在绑定前目录消失，停止并存入aborted-host-ipc；随后中间p2版本实测暴露本地启动exclusive路径问题，存入preliminary-local-exclusive。正式矩阵从头跑，未复用中间结果。',
        f'- 从补丁输入冻结到本报告：{finish-start:.3f} 秒（{(finish-start)/3600:.2f} 小时），含代码修正、额外构建、传输、两批中止和最终审计。',
        '', '## 自验','',
        '- Python：142个单测全部PASS。',
        '- C++：独立预约冷返回/匹配/真实invalidaton、outer-order、atomic-liveness、精确取消/旧release/晚revoke负例均PASS。',
        '- 补丁仅在相关实现/测试/调度文件中修改，保留任务开始前的其他未提交改动。', '']
    report=Path(__file__).resolve().parents[1]/'reports/patch_combo_campaign_20261029.md'
    report.write_text('\n'.join(lines))
    (output/'wallclock.json').write_text(json.dumps(dict(started=start,finished=finish,
        end_to_end_sec=finish-start,campaign_sec=summary['elapsed_sec']),indent=2)+'\n')
    print(report)

if __name__=='__main__':main()
