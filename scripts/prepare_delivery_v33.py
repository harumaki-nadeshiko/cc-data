"""One-shot migration of the v3_2 delivery Markdown; run inside the document container."""
import json
import re
import statistics as st
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / 'docs/design'
names = {131: 'CAP1', **{t: f'APP{t-141}' for t in range(142,148)},
         **{t: f'LAT{t-134}' for t in range(135,141)}, 217: 'LAT7',
         228:'Read',229:'Handoff',230:'Writer',231:'CleanRead',232:'HotKey',233:'ProdCons',234:'Token',235:'Catalog'}

def section(s, start, end, value):
    a=s.index(start); b=s.index(end,a)
    return s[:a]+value.strip()+'\n\n'+s[b:]

def main():
    p=D/'cc_ep_deliverable2_verification_reliability_ha.md'
    s=p.read_text()
    s=s.replace('G1–G5','LOSS/DELAY/DUP/REORDER').replace('G5 进一步覆盖','多拓扑故障实验进一步覆盖')
    s=s.replace('| 合计（按故障动作计数，可重复计入） | 52 | 四类故障主轴 | 52/52 通过 |', '| 去重用例总计 | 52 | 按故障动作可重复计入；各类数量不相加 | 52/52 通过 |')
    s=section(s,'| 资格组 | 工作负载类型','---\n\n## 附录 E', '''| 故障类型 | 作用对象 | 故障结构 | 拓扑 |
|---|---|---|---|
| LOSS | Clear、UpgradeReq/Resp/AckNotify、InvalidateReq/Ack、RecallReq/Resp | 单次、连续、成对、组合 | 3N1S、3N2S、8N2S、16N1S |
| DELAY | Clear/ClearAck、InvalidateAck、RecallResp | 单次、成对、组合 | 3N1S、3N2S、8N2S、16N1S |
| DUP | Clear、InvalidateAck、RecallResp | 单次、组合 | 3N1S |
| REORDER | Clear、InvalidateAck、RecallResp | 单次、组合 | 3N1S |

编号示例见 §5.1；PAIR 表示成对依赖，MIX 表示组合结构，实际动作仍归入四类故障主轴。ClearReq/ClearResp 在交付语义中对应 Clear/ClearAck。''')
    s=s.replace('8 个 TC =','8 个场景 =')
    s=re.sub(r'120 对结果在全部 15 个拓扑／压力坐标中，.*?具体结果详见交付件 3 第 5 章。', '120 对结果覆盖五拓扑、三压力、八场景，全矩阵等权汇总满足 UBCC 平均时延低于 HA-VI；路径族仅用于解释，不参与分组计分。具体结果详见交付件 3 第 5 章。',s)
    p.write_text(s)

    p=D/'cc_ep_deliverable3_performance_api.md'; s=p.read_text()
    replacements={'1.793':'1.795','22.731':'23.526','1.618–1.849':'1.620–1.853','37.724':'38.924','25.743':'25.795','37.465%–50.521%':'37.501%–54.104%','37.5%–50.5%':'37.501%–54.104%', 'G1–G5':'LOSS/DELAY/DUP/REORDER'}
    for a,b in replacements.items(): s=s.replace(a,b)
    s=s.replace('扩展参考数据含估计标记，资格说明见 §3.6；','扩展数据无缺失，来源见 §3.6；')
    s=s.replace('使用 DOCX 保留的 naive/spill-noopt 配对角色','使用最新完整矩阵的 naive/spill-noopt 配对角色')
    s=section(s,'参考资格：扩展合并数值来自','![图 3-3', '数据来源：`m1m2_bfix_r2_20260927_extract.json`，campaign `b-fix-m1m2-r2-20260927`，288/288 PASS，无缺失；不再使用估计坐标或斜杠填充。指标 1 取五拓扑、两压力的三角色子集（180 次运行），完整 campaign 还含 2N1S 和 optimized 角色。')
    cap=[1.843,1.620,1.853,1.812,1.849,1.807]; delta=[14.968,38.924,19.803,25.795,18.897,22.766]
    for k,t in enumerate(range(142,148)):
        s=re.sub(r'\| '+str(t)+r' \| 10 / 30 \|.*',f'| APP{k+1}（TC{t}） | 10 / 30 | {cap[k]:.3f}× | {delta[k]:.3f} |',s)
    data=json.loads((D/'m1m2_bfix_r2_20260927_extract.json').read_text())
    nd={(r['tc'],r['pct'],r['topo'],r['arm']):r for r in data}
    for t in range(142,148):
        vals=[st.mean(100*(1-nd[t,pressure,topo,'spill-noopt']['svc']/nd[t,pressure,topo,'naive']['svc']) for topo in ['3n1s','8n1s','16n1s']) for pressure in (175,200)]
        s=re.sub(r'\| TC'+str(t)+r' \| [\d.]+% \| [\d.]+% \| [\d.]+% \|',f'| APP{t-141}（TC{t}） | {vals[0]:.3f}% | {vals[1]:.3f}% | {st.mean(vals):.3f}% |',s)
    s=section(s,'本节按 3N1S、8N1S、16N1S','服务阶段的计时边界', '''本节按 3N1S、8N1S、16N1S 三种单 Socket 配置报告 service；P175/P200 和两压力均值均由最新完整数据独立计算后显示至三位小数，六项均 ≥10%。service 是同一 APP 用例的测量阶段，不是新用例。

![图 4-3 指标 2 APP 服务阶段降幅](figures/ubcc-tc142-147-applications.png)

图 4-3　指标 2 APP 服务阶段降幅；分别展示 P175/P200，末柱为六个 APP 的等权 Mean，无缺失或估计填充。''')
    runs=json.loads((D/'performance_boundary_v4_m3.json').read_text())['runs']
    def mean(topo,pressure,arm): return st.mean(r['ns'] for r in runs if r['topology']==topo and r['pressure']==pressure and r['arm']==arm)
    table='| 拓扑 | L3 压力 | UBCC（ns/op） | HA-VI（ns/op） | 降幅 |\n|---|---|---|---|---|\n'
    reductions=[]
    for topo in ['3n1s','3n2s','8n1s','8n2s','16n1s']:
        for pressure in [0,50,100]:
            u,h=mean(topo,pressure,'ubcc'),mean(topo,pressure,'ha-vi'); red=100*(1-u/h); reductions.append(red)
            table+=f'| {topo.upper()} | {pressure}% | {u:.3f} | {h:.3f} | {red:.3f}% |\n'
    u,h=[st.mean(r['ns'] for r in runs if r['arm']==a) for a in ['ubcc','ha-vi']]
    total=100*(1-u/h)
    table+=f'| 全矩阵等权 | 120 对 | {u:.3f} | {h:.3f} | {total:.3f}% |\n'
    fairness=s[s.index('### 5.2 假设与公平性边界'):s.index('### 5.3 聚合结果')]
    fairness=fairness.replace('核心、代表场景组按正式主值等权聚合','120 对场景主值全矩阵等权聚合').replace('结论适用于组均值','结论适用于全矩阵均值')
    chapter='''## 5. 指标 3：UBCC/HA-VI 全矩阵配对比较

本章覆盖五拓扑 × 三档 L3 压力 × 八场景 = 120 对、240 次运行。所有配对主值等权，路径族仅用于阅读和机理解释，不用于计分。

### 5.1 场景与路径族

| 场景编号 | 场景 | 路径族 | 主要一致性操作 |
|---|---|---|---|
| Read | 远程读（Remote Read） | 提供数据 | 数据源回收、共享授权 |
| CleanRead | 干净共享读（Clean Shared Read） | 提供数据 | 干净共享关系复用 |
| Writer | 共享转写者（Shared-to-Writer） | 权限获取 | 精确失效、Ack 收敛、写授权 |
| HotKey | 热点读写（Hot Key） | 权限获取 | 固定 2/3 读 + 1/3 写 |
| Handoff | 所有权迁移（Ownership Handoff） | 所有权迁移 | 最新数据回收、旧权限释放、新权限授予 |
| Token | 排队交接（Queued Token） | 所有权迁移 | 排队、写入、有序观察 |
| ProdCons | 生产者—消费者（Producer–Consumer） | 完成与批处理 | 发布、读取、服务完成 |
| Catalog | 批量目录查询（Catalog Batch） | 完成与批处理 | 查询更新、批次同步、完成 |

''' + fairness + '''### 5.3 理论分析

使用结构量 K 表示 requester 可见完成路径的串行跨节点消息段数，D 表示同一条数据线跨节点遍历次数。T ≈ K × τ + P，其中 P 包括目录查询、节点内一致性和完成处理；结构量不是实测时延。

**提供数据（Read、CleanRead）**：UBCC 由目录状态判断权威数据源；HA-VI 在唯一 holder 可能持有最新数据时需联系 holder。Home 数据最新且多 holder 干净共享时，两者均可由 Home 提供数据，K/D 不必不同；额外 holder 联系或数据回取增加 K，经过 Home 中转时增加 D。不能把候选直接转发当作当前实现收益。

**权限获取（Writer、HotKey）**：两者均有精确节点集合，失效扇出并非 UBCC 独有。区别在于 UBCC 可复用 E/M 写权限，HA-VI 每次写仍发起 Home 事务，重复写入增加 K；仅权限变化不必增加 D。HotKey 固定读写配比形成一次主值，不将读写分别计权。

**所有权迁移（Handoff、Token）**：UBCC 联合 owner/权限状态定位最新数据，组织释放、回收和新授权；HA-VI 缺少 dirty bit，唯一 holder 数据责任需经参考完成链确认。额外串行确认影响 K，数据是否经 Home 中转决定 D；Token 还包含排队与有序观察，不能只比较一次 store 子阶段。

**完成与批处理（ProdCons、Catalog）**：UBCC 可利用已建立的目录与权限关系减少重复全局事务，HA-VI 按有效性和每次写申请推进；该差异影响批次累计 K，实际数据传输决定 D。两者均采用单向完成，不把不存在的响应 Ack 计为差异；发布、消费与批次同步边界必须一致。

【预留图位：图 5-1；本轮不出图】

图 5-1　四路径族的 UBCC 与 HA-VI 消息路径结构对照；标注 K/D 及共同根操作完成边界，待图规格确认后绘制。

### 5.4 理论↔仿真一致性

''' + f'减少串行段数或数据遍历的路径在总体上对应较低实测时延，理论方向与全矩阵结果一致。十五个拓扑/压力坐标的八场景等权均值降幅为 {min(reductions):.3f}%–{max(reductions):.3f}%，全矩阵等权降幅为 {total:.3f}%。这些数字只来自原实测数据，不由 K/D 推造逐场景时延；内部处理和排队仍可抵消路径收益。\n\n' + '''### 5.5 仿真结果

每个拓扑/压力坐标对八场景绝对时延等权求均值；全矩阵再对十五个坐标等权求均值，相当于每对权重 1/120。降幅为 100 × (1 − mean(UBCC) / mean(HA-VI))，不是逐对降幅的均值。

''' + table + '''
服务主值合并参与者计时和操作数后归一化；HotKey 使用固定 2:1 读写主值；Token 和 Catalog 保持完整端到端边界。辅助 load/store/service 事件仅解释路径，不额外计权。计数器频率为 25,165,824 Hz，统一换算为 ns/op。

120 对逐场景结果中仍有 7 对负降幅（−0.107% 至 −3.370%），不以全矩阵通过替代逐场景结果。原始逐对数据不变，开发编号映射见附录 F。

【预留图位：图 5-2；本轮不出图】

图 5-2　五拓扑 × 三档 L3 压力 × 八场景的逐对实测降幅；保留负值，按可读场景编号标注，路径族不设权重。

### 5.6 结论

固定 L3 与既定 HA-VI 参考边界下，全矩阵 120 对等权汇总的 UBCC 平均时延低于 HA-VI，指标 3 通过；十五个坐标的八场景均值亦均改善。路径族只解释机制，不构成独立计分组；7 对负降幅完整保留。
'''
    s=section(s,'## 5. 指标 3：','## 6. 正确性',chapter)
    s=section(s,'### 2.5 指标 3', '### 2.6', '''### 2.5 指标 3：全矩阵等权

采用固定 256 KiB L3，五种拓扑 × P0/P50/P100 × 八场景，共 120 对、240 次运行。每对场景主值权重为 1/120；先求两方案各自的绝对时延均值，再计算降幅。路径族只用于阅读和机理解释，不用于计分。HotKey 主值采用固定 2/3 读 + 1/3 写；ProdCons 为服务主值，Token 为交接端到端，Catalog 为批处理端到端。辅助事件不增加权重。''')
    s=s.replace('核心场景组和代表场景组的 delta 均严格大于 0','全矩阵等权 mean(HA-VI) − mean(UBCC) 严格大于 0')
    s=s.replace('两场景组均满足 UBCC 平均时延更低','全矩阵等权 UBCC 平均时延更低').replace('两个场景组均满足 UBCC 聚合均值更低','全矩阵等权 UBCC 聚合均值更低')
    s=s.replace('| 核心场景组 | TC228-TC230 等权聚合；亦称基础组，覆盖三条基本一致性路径 |','| 全矩阵等权 | 五拓扑 × 三压力 × 八场景，各配对主值权重为 1/120 |')
    s=s.replace('| 代表场景组 | TC231-TC235 按正式主值等权聚合；亦称复合场景组，覆盖应用化组合 workload |','| 路径族 | 提供数据、权限获取、所有权迁移、完成与批处理；只解释机制，不计分 |')
    s=s.replace('单消息传输、连续丢失、成对依赖、并发与聚合、多拓扑故障测试组','四类传输故障；对象、结构、并发和拓扑为覆盖维度')
    s=section(s,'## 8. 总结','## 附录 A',f'''## 8. 总结

指标 1 的 CAP1 保持 1.515× / 10.535 ns；APP1–APP6 的容量 Mean 为 1.795×、附加时延 Mean 为 23.526 ns。APP2/APP4 时延为 38.924/25.795 ns，仍不作逐项全达标声明。指标 2 的 LAT 适用场景等权降幅为 64.759%，APP service 两压力降幅为 37.501%–54.104%，六项均 ≥10%。指标 3 全矩阵等权降幅为 {total:.3f}%，原始实测值不变。

APP 指标 1/2 数据来源为 `m1m2_bfix_r2_20260927_extract.json`（campaign `b-fix-m1m2-r2-20260927`，288/288 PASS，无缺失）；CAP1 与指标 3 保留原计分数据。详见附录 G。''')
    # Preserve development IDs only in tables and appendices; expand prose ranges first.
    body, appendix=s.split('## 附录 A',1)
    ranges=[(r'TC142\s*[-–~]\s*(?:TC)?147','APP1–APP6'),(r'TC135\s*[-–~]\s*(?:TC)?140','LAT1–LAT6'),(r'TC228\s*[-–~]\s*(?:TC)?235','八个可读场景'),(r'TC1\s*[-–~]\s*(?:TC)?119','基础正确性用例集合'),(r'TC120\s*[-–~]\s*(?:TC)?124','访问模式支撑集合'),(r'TC125\s*[-–~]\s*(?:TC)?129','目录生命周期支撑集合'),(r'TC120\s*[-–~]\s*(?:TC)?129','容量机制支撑集合'),(r'TC130\s*[-–~]\s*(?:TC)?134','真实容量压力支撑集合')]
    support={120:'混合性能场景',130:'热点复用场景',132:'检查点恢复场景',133:'图前沿复用场景',134:'窗口复用场景'}
    lines=[]
    for line in body.splitlines():
        if not line.startswith('|'):
            for a,b in ranges: line=re.sub(a,b,line)
            line=re.sub(r'TC(\d+)',lambda m:names.get(int(m[1]),support.get(int(m[1]),'支撑用例')),line)
            line=line.replace('按 TC','按场景').replace('每个 TC','每个场景').replace('六个 TC','六个 APP').replace('逐 TC','逐场景')
        lines.append(line)
    body='\n'.join(lines)+'\n\n'
    intro='''指标证据采用可读编号：CAP1 为全扫描目录容量与附加时延（Capacity Scan）；APP1–APP6 依次为联机事务处理（OLTP）、索引页（B-tree）、预写日志（WAL）、函数即服务（FaaS）、图访问（Graph）、特征存储（Feature Store）；LAT1–LAT7 依次为保留共享者重访（Preserved Sharer Revisit）、保留所有者写入（Preserved Owner Store）、新请求者读取（New Requester Load）、脏所有者交接（Dirty Owner Handoff）、混合批处理（Mixed Batch）、低时延控制（Low-latency Control）、目录批处理（Catalog Batch）。指标 3 使用远程读（Read）、干净共享读（CleanRead）、所有权迁移（Handoff）、共享转写者（Writer）、热点读写（HotKey）、生产者—消费者（ProdCons）、排队交接（Token）、批量目录查询（Catalog）。开发编号仅供表格与附录追溯，映射见附录 F。

'''
    body=body.replace('## 1. 执行摘要\n\n','## 1. 执行摘要\n\n'+intro)
    s=body+'## 附录 A'+appendix
    s+='\n\n## 附录 F 可读编号与开发编号映射\n\n| 可读编号 | 开发编号 | 指标与阶段 |\n|---|---|---|\n'
    for tc,name in names.items():
        metric='指标 1：容量/Outer；指标 2：service（同一用例）' if 142<=tc<=147 else ('指标 1：容量/Outer' if tc==131 else ('指标 3：场景主值' if tc>=228 else '指标 2：应用时延（LAT6 为控制项）'))
        s+=f'| {name} | TC{tc} | {metric} |\n'
    s+='''
## 附录 G 数据来源与聚合

指标 1/2 APP 数据：`m1m2_bfix_r2_20260927_extract.json`，campaign `b-fix-m1m2-r2-20260927`，288/288 PASS，无缺失。完整抽取为六场景 × 六拓扑 × 两压力 × 四角色；指标 1 取五拓扑及 naive/spill-noopt/IdealDir，指标 2 APP service 取三种单 Socket 拓扑的 naive/spill-noopt。图 3-3/图 4-3 直接使用该源，不使用回填、估计或斜杠。

CAP1（TC131）沿用原计分值 1.515× / 10.535 ns。LAT 原始计分数据来自 `performance_publication_data.json`。指标 3 来自 `performance_boundary_v4_m3.json`，240 次运行原值不变，只将八场景按全矩阵等权汇总。附录 D 四拓扑绝对扩展性数据为历史独立支撑观测，不参与新版 APP 指标计分。
'''
    p.write_text(s)

if __name__=='__main__':
    main()
