#!/usr/bin/env python3
"""Generate the UBCC delivery deck; run in ubcc-dev:ubuntu20.04.

Dependencies: python-pptx, Pillow; --render additionally needs soffice and
PyMuPDF. Example: python3 scripts/generate_delivery_overview_ppt.py
  --output-dir /output --render
All reported measurements are transcribed from the three design deliverables.
"""
import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
FIG = ROOT / 'docs/design/figures'
NAVY, BLUE, ORANGE = '142D4E', '285E8E', 'DC8738'
GRAY, LIGHT, WHITE = '607086', 'EDF3F8', 'FFFFFF'
FONT = 'Microsoft YaHei'
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(16), Inches(9)
titles = []


def rect(s, x, y, w, h, color):
    sh = s.shapes.add_shape(1, Inches(x), Inches(y), Inches(w), Inches(h))
    sh.fill.solid()
    sh.fill.fore_color.rgb = RGBColor.from_string(color)
    sh.line.fill.background()
    # Override the default Office theme's shape shadow.
    sh._element.spPr.append(OxmlElement('a:effectLst'))
    return sh


def text(s, x, y, w, h, value, size=22, color=NAVY, bold=False):
    box = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(.03)
    tf.margin_top = tf.margin_bottom = Inches(.03)
    for i, line in enumerate(value.split('\n')):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = line
        p.font.name, p.font.size, p.font.bold = FONT, Pt(size), bold
        p.font.color.rgb = RGBColor.from_string(color)
        p.space_after = Pt(0)
        p.line_spacing = 1.12
        # Keep Latin identifiers together rather than wrapping mid-word.
        p._p.get_or_add_pPr().set('latinLnBrk', '0')
        for run in p.runs:
            rp = run._r.get_or_add_rPr()
            ea = OxmlElement('a:ea')
            ea.set('typeface', FONT)
            rp.append(ea)
    return box


def slide(title, section, source):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    titles.append(title)
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = RGBColor.from_string(WHITE)
    rect(s, .7, .43, .08, .24, ORANGE)
    text(s, .9, .4, 12.8, .32, section.replace('D1  /', '协议架构  /').replace('D2  /', '验证与可靠性  /').replace('D3  /', '性能与集成  /'), 12, BLUE, True)
    text(s, .7, .99, 14.6, .68, title, 30, NAVY, True)
    rect(s, .7, 1.83, 14.6, .014, 'DCE5ED')
    rect(s, .7, 1.81, .72, .055, ORANGE)
    rect(s, .7, 8.39, 14.6, .012, 'DCE5ED')
    text(s, .7, 8.55, 13.4, .23, source, 9, GRAY)
    text(s, 14.4, 8.51, .95, .3, '%02d / 16' % len(titles), 11, BLUE, True)
    s.notes_slide.notes_text_frame.text = source
    return s


def bullets(s, items, x=.8, y=2.2, w=14.4, step=1.04, size=23):
    for i, item in enumerate(items):
        text(s, x, y+i*step+.02, .38, .3, '%02d' % (i+1), 12, ORANGE, True)
        text(s, x+.48, y+i*step, w-.48, step-.1, item, size)


def table(s, headers, rows, widths, x=.7, y=2.2, row=.64, size=19):
    assert len(headers) == len(widths)
    for i, cells in enumerate([headers] + rows):
        xx = x
        summary = str(cells[0]) in ('合并均值', '去重用例总计')
        for j, (cell, width) in enumerate(zip(cells, widths)):
            rect(s, xx, y+i*row, width, row,
                 NAVY if i == 0 else (LIGHT if i % 2 or summary else WHITE))
            if i:
                rect(s, xx, y+(i+1)*row-.008, width, .008, 'DCE5ED')
            value = str(cell)
            numeric = j > 0 and all(c in '0123456789.%×−/ ≥<' for c in value)
            box = text(s, xx+.16, y+i*row+.035, width-.32, row-.07,
                       value, min(size, 17) if i == 0 else size,
                       WHITE if i == 0 else (ORANGE if value.startswith('−') else BLUE if numeric else NAVY),
                       i == 0 or summary or numeric)
            box.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            for p in box.text_frame.paragraphs:
                p.line_spacing = 1.05
                if numeric:
                    p.alignment = PP_ALIGN.CENTER
            xx += width


def pic(s, name, x, y, w, h):
    p = FIG / name
    with Image.open(p) as im:
        iw, ih = im.size
    scale = min(w/iw, h/ih)
    ww, hh = iw*scale, ih*scale
    s.shapes.add_picture(str(p), Inches(x+(w-ww)/2), Inches(y+(h-hh)/2),
                         width=Inches(ww), height=Inches(hh))


def card(s, x, y, w, label, value, detail):
    rect(s, x, y, w, 1.65, LIGHT)
    rect(s, x, y, .055, 1.65, ORANGE)
    text(s, x+.24, y+.15, w-.48, .32, label, 14, GRAY)
    text(s, x+.24, y+.51, w-.48, .68, value, 34, BLUE, True)
    text(s, x+.24, y+1.25, w-.48, .3, detail, 12, GRAY)


def build():
    s = slide('UBCC 跨节点缓存一致性方案', 'UBCC  /  三项报告与测试矩阵成果汇报', 'UBCC · 交付总览')
    rect(s, .7, 2.15, 9.5, 5.7, NAVY)
    text(s, 1.15, 2.65, 8.5, .4, 'ARCHITECTURE / VERIFICATION / PERFORMANCE', 13, 'AAC6DF', True)
    text(s, 1.15, 3.5, 8.5, 1.7, '独立全局目录\n连接跨节点一致性', 39, WHITE, True)
    rect(s, 1.2, 5.8, .7, .05, ORANGE)
    text(s, 1.15, 6.35, 8.3, 1.0, '协议体系结构 · 形式化验证与可靠性\n性能验收与集成接口', 20, WHITE)
    for i, (label, detail) in enumerate([
            ('容量扩展', '分层元数据，固定片上预算'),
            ('权限仲裁', '精确目录，统一全局提交点'),
            ('集成交付', '三册报告与测试矩阵附件')]):
        y = 2.6+i*1.72
        text(s, 10.8, y, 4.1, .3, '0%d' % (i+1), 14, ORANGE, True)
        text(s, 10.8, y+.45, 4.1, .5, label, 26, NAVY, True)
        text(s, 10.8, y+1.04, 4.1, .4, detail, 16, GRAY)

    s = slide('交付总览与三项指标结论', '总览', '来源：D1 §1；D2 §1、§5；D3 §1、§5')
    text(s, .8, 2.12, 14.4, .7, '协议架构 → 正确性与故障恢复 → 性能与集成\n附件：测试矩阵表格文档，提供逐 TC 场景与数值追溯', 18)
    table(s, ['指标', '结果', '验收门槛 / 结论'], [
        ['1 · 等效追踪容量', 'CAP1 1.515×；APP1–6 均值 1.795×', '≥1.500×，达标'],
        ['1 · 目录溢出附加时延', 'CAP1 21.070 cycle；APP1–6 均值 47.052 cycle', '<50 cycle，达标'],
        ['2 · 适用场景等权平均降幅', 'LAT1–LAT7 64.759%；APP1–6 服务 37.501%–54.104%', '≥10%，达标'],
        ['3 · UBCC 相对 HA-VI', '全矩阵等权 15.016%\n15 坐标 11.599%–24.631%', '五拓扑 × 三压力\n120 对全矩阵等权，达标']], [4.3, 6.0, 4.4], y=2.92, row=.75, size=17)
    for i, (value, label) in enumerate([
            ('78/78', '指标 1/2 · 含 6 次时延角色'), ('240/240', '配对'),
            ('84/84', '正确性 TC1-119'), ('52/52', '故障资格')]):
        x = .7+i*3.7
        rect(s, x, 7.48, 3.5, .73, LIGHT)
        text(s, x+.12, 7.54, 1.35, .34, value, 18, BLUE, True)
        text(s, x+1.48, 7.53, 1.95, .58, label, 10, GRAY)
    text(s, .8, 7.03, 14.4, .32, '正确性门禁全部通过   /   统一时基：2 GHz，1 cycle = 0.5 ns；性能数据全篇以 cycle 计', 14, BLUE)

    s = slide('独立 Outer 层，分离全局与节点内职责', 'D1  /  方案概述', '来源：D1 §1–§3；图：ubcc-system-architecture.png')
    pic(s, 'ubcc-system-architecture.png', .65, 2.15, 10.1, 5.95)
    bullets(s, ['节点内 gem5 CHI 保持本地一致性职责', 'EP 边界转换请求、数据与完成', 'Home UBCC 控制器统一全局权限仲裁', 'ResidentDir 与 H64 Backstore 独立管理元数据容量'], x=11, y=2.35, w=4.2, step=1.37, size=21)

    s = slide('分层目录：热点驻留，冷元数据扩容', 'D1  /  ResidentDir + Bloom + H64 Backstore', '来源：D1 §3.2；图：ubcc-metadata-fanout-scaling.png')
    pic(s, 'ubcc-metadata-fanout-scaling.png', .65, 2.05, 10, 5.95)
    bullets(s, ['ResidentDir：片上 SRAM\ntag / state / epoch / sharers', 'Bloom：分组过滤；三条查询路径为 ResDir Hit、ResDir Miss+BF Hit、BF Miss', 'H64 Backstore：metadata DRAM；64 B bucket 开放寻址哈希；仅存目录元数据', '固定 512 KiB 片上预算\n有效覆盖按地址去重计算'], x=10.95, y=2.2, w=4.4, step=1.47, size=19)

    s = slide('全局 MESI 与两阶段提交', 'D1  /  全局一致性语义', '来源：D1 §3–§4；D3 §2.6、附录 F')
    table(s, ['G_I', 'G_S', 'G_E', 'G_M'], [['无有效副本', '共享只读', '干净独占', '修改独占']], [3.65]*4, y=2.2, row=.6, size=22)
    bullets(s, ['owner 由 one-hot sharer 推导；精确选择 Recall / Invalidate 目标', 'Grant 阶段保留权限；committed 与 intended 分离', '匹配 Clear 后提交目标状态，并退役对应 outstanding', 'epoch / reqId 单调与身份校验：旧消息不推进新事务', '单向完成语义：数据与权限可观察即根操作完成，不等待同步 ClearResp'], y=3.7, step=.84, size=22)

    s = slide('三条关键路径，共用一个提交点', 'D1  /  远程读 · 所有权迁移 · 共享转写者', '来源：D1 §5；图：ubcc-protocol-paths.png')
    # Keep the complete sequence diagram intact: equal-third crops used to
    # cut adjacent panels and made message labels too small to read.
    pic(s, 'ubcc-protocol-paths.png', .75, 2.08, 9.1, 6.05)
    for i, (label, desc) in enumerate([
            ('远程读', '定位权威数据源\n返回数据与共享授权'),
            ('所有权迁移', '旧 owner 释放权限与最新数据\n新 owner 获得单一写权限'),
            ('共享转写者', '精确失效实际 sharer\nAck 集合收敛后授权')]):
        x, y = 10.15, 2.15+i*1.46
        text(s, x, y, 5.1, .45, label, 23, BLUE, True)
        text(s, x, y+.56, 5.1, .85, desc, 19)
    rect(s, 10.1, 6.72, 5.2, 1.38, LIGHT)
    text(s, 10.3, 6.87, 4.8, 1.1, '先回收数据与确认目标，再授权。\nrequester 本地完成后发送 Clear；\nHome 校验身份并提交。', 17, BLUE, True)

    s = slide('方案选择：精确全局 MESI 目录＋边界转换', 'D1  /  全局目录方案与状态集合', '来源：D1 §2.4–§2.6；机制对比，不作为额外性能测量')
    table(s, ['维度', '多节点系统级 CHI HN-F', '全局 MESI 目录＋边界协议转换'], [
        ['存储', '全局目录＋CHI 通道与事务字段', '2-bit 状态＋节点位图；冷容量分层扩展'],
        ['时延', '原生 CHI；可用 DMT/DCT 直接提供数据', '边界映射；远程提供数据经 Home 中转'],
        ['流量', '取决于过滤精度、snoop 与数据路由', '精确失效降低控制流量；中转增加数据遍历'],
        ['复杂度', '复用标准资产；管理通道、credit 与 ID', '语义集中；EP 负责跨域完成关联'],
        ['状态转换', '依 CHI 版本、目录及 agent 能力', 'I/S/E/M 权限清晰，提交点明确']], [1.45, 6.25, 6.9], row=.66, size=18)
    text(s, .85, 6.45, 14.2, .75, '选择 MESI：E 相对 MSI 的增益覆盖常见私有读后写；与 MSI 同为 2-bit；I/S/E/M 覆盖主要权限关系。', 21, BLUE, True)
    text(s, .85, 7.3, 14.2, .95, '说明：CHI 缓存同样含 UniqueClean / UniqueDirty（对应 E / M），故“干净独占本地升级”并非 MESI 独有。\n按瓶颈引入增强：远程中转→直接转发；持续脏共享→O；干净共享供数→F；已有系统级 CHI fabric 或互操作需求→全局 HN-F。', 16)

    s = slide('从形式化模型到故障资格的分层验证', 'D2  /  验证体系与总体结论', '来源：D2 §1–§2、§7；图：ubcc-verification-stack.png')
    pic(s, 'ubcc-verification-stack.png', .65, 2.2, 7.2, 5.9)
    table(s, ['验证内容', '结果'], [
        ['目录核心状态与提交顺序', '通过'], ['Recall / Invalidate / Upgrade / Clear 活性', '通过'],
        ['EP-RNF snoop 仲裁', '通过'], ['多 PA / 多 Socket 隔离', '通过'],
        ['O3 处理器同步语义', '通过'], ['丢包、重复、乱序故障资格', '52/52']], [5.8, 1.4], x=8.1, y=2.4, row=.76, size=18)
    text(s, 8.2, 7.9, 7, .35, '拓扑覆盖：3N1S、3N2S、8N2S、16N1S', 17, BLUE)

    s = slide('形式化结果：安全性与活性分别核验', 'D2  /  TLA+ 与定向机制验证', '来源：D2 §3；focused 模型活性由定向可执行验证支持')
    table(s, ['模型组', 'Safety', 'Liveness / 验证方式'], [
        ['UBCC 目录核心', '通过', '通过'], ['传输故障模型', '通过', '通过'],
        ['多 PA / 多 Socket 隔离', '通过', '通过'],
        ['EP-RNF snoop 仲裁', '通过 · 328 个状态', '定向端到端验证通过'],
        ['committed waiter 精确退役', '通过 · 274,593 个状态', '退役与升级重放定向验证通过']], [5.6, 4.1, 4.9], row=.77, size=21)
    bullets(s, ['Safety：单一写 owner、epoch 不回退、重复 Ack 不重复推进、匹配 Clear 才提交', 'Liveness：公平调度、消息最终可达条件下，请求推进、确认收敛与 waiter 重放'], y=7.02, step=.59, size=18)

    s = slide('传输故障资格矩阵 52/52', 'D2  /  可恢复传输故障', '来源：D2 §4–§5；类型 LOSS/DELAY/DUP/REORDER，结构 SINGLE/SEQ/PAIR/MIX')
    text(s, .8, 2.15, 14.4, .8, '两阶段提交 · epoch/reqId 校验 · Ack 位图 · tombstone 幂等 · waiter 去重与重放', 22, BLUE, True)
    table(s, ['故障类型', '覆盖消息动作', '通过'], [
        ['LOSS 丢失', '单次、连续、成对、组合与拓扑故障中的丢失动作', '37/37'],
        ['DELAY 延迟', '延迟投递、部分 Ack 与成对 Clear 故障', '13/13'],
        ['DUP 重复', 'Clear、Invalidate、Recall 的重复送达', '6/6'],
        ['REORDER 乱序', 'Clear、Invalidate、Recall 的顺序变化', '6/6'],
        ['去重用例总计', '按故障动作可重复计入；各类数量不相加', '52/52']], [2.6, 9.3, 2.7], y=3.1, row=.66, size=20)
    text(s, .8, 7.2, 14.4, .85, '作用对象：Clear / ClearAck / Upgrade / Invalidate / Recall    用例编号：<类型>-<结构>-<对象>（如 LOSS-SEQ-UpgradeReq）\n覆盖维度：作用对象 · 故障结构 · 并发规模 · 拓扑（3N1S、3N2S、8N2S、16N1S）', 18, BLUE, True)

    s = slide('指标 1：容量扩展与附加时延均达标', 'D3  /  等效追踪容量与目录溢出成本', '来源：D3 §2.3、§3；扩展观测按 APP 合并，容量 GM / 附加时延 AM')
    card(s, .7, 2.1, 7.15, 'CAP1 固定 512 KiB 预算 · 容量', '1.515×', '99,293 / 65,536；门槛 ≥1.500×')
    card(s, 8.1, 2.1, 7.15, 'CAP1 目录溢出附加时延', '21.070 cycle', '512 KiB 溢出路径 − 2 MiB 无溢出参考；门槛 <50 cycle')
    table(s, ['扩展应用', '容量 GM', '附加时延 AM（cycle）'], [
        ['OLTP 缓冲池（APP1）', '1.843×', '29.936'], ['索引页访问（APP2）', '1.620×', '77.848'],
        ['WAL（APP3）', '1.853×', '39.606'], ['FaaS 热调用（APP4）', '1.812×', '51.590'],
        ['图 frontier（APP5）', '1.849×', '37.794'], ['Feature store（APP6）', '1.807×', '45.532'],
        ['合并均值', '1.795×', '47.052']], [6.7, 3.3, 4.6], y=4.0, row=.45, size=17)
    text(s, .85, 7.82, 14.2, .4, '五拓扑 × P175/P200 · 60 配置 / 180 次运行。合并均值达标；APP2 / APP4 单项附加时延超 50 cycle。', 15)

    s = slide('指标 2：适用场景等权平均降幅 64.759%', 'D3  /  应用端到端时延与服务阶段扩展', '来源：D3 §2.4、§4.1–§4.6；service 阶段不含逐批压力写入与屏障')
    text(s, .8, 2.15, 14.4, .65, '合同值 64.759% ≥10%：LAT1–LAT7 中 optimized 对比 naive，适用场景按降幅等权。', 23, BLUE, True)
    table(s, ['合同计分场景（LAT）', '降幅'], [
        ['LAT1 已有 sharer 重访', '98.305%'], ['LAT2 已有 owner 写入', '96.667%'],
        ['LAT3 新 requester 读取', '25.000%'], ['LAT4 脏 owner 交接', '−13.333%'],
        ['LAT5 混合批处理', '97.302%'], ['LAT7 Catalog 批处理', '84.615%']], [4.9, 2.1], y=3.15, row=.56, size=18)
    table(s, ['扩展 service（APP1–6）', '两压力等权降幅'], [
        ['OLTP 缓冲池（APP1）', '44.332%'], ['索引页（APP2）', '48.743%'],
        ['WAL（APP3）', '37.501%'], ['FaaS（APP4）', '42.314%'],
        ['图 frontier（APP5）', '46.940%'], ['Feature store（APP6）', '54.104%']], [4.8, 2.5], x=8, y=3.15, row=.56, size=18)
    text(s, .8, 7.35, 7, .8, '适用门槛：naive ≥1,000 cycle；\nLAT6（238.418 cycle）为中性控制项，不进入聚合。', 18)
    text(s, 8.1, 7.35, 7.1, .8, '扩展 37.501%–54.104%，全部 ≥10%；\n三种单 Socket 拓扑、两档目录压力等权（service 阶段）。', 18, BLUE, True)

    s = slide('指标 3：全矩阵等权降幅 15.016%', 'D3  /  UBCC 与 HA-VI 配对比较', '来源：D3 §5；每坐标 8 场景等权，表内为该坐标降幅；120 对等权得全矩阵')
    for x, value, label in [( .7, '15.016%', '全矩阵等权降幅'), (5.65, '120 对 / 240 次', '五拓扑 × 三压力'), (10.6, '7 对负降幅', '原始结果完整保留')]:
        rect(s, x, 2.13, 4.7, .96, LIGHT)
        text(s, x+.18, 2.2, 4.3, .4, value, 23, BLUE, True)
        text(s, x+.18, 2.67, 4.3, .25, label, 12, GRAY)
    table(s, ['拓扑', 'P0', 'P50', 'P100'], [
        ['3N1S', '11.599%', '12.748%', '13.708%'],
        ['3N2S', '13.587%', '14.285%', '13.565%'],
        ['8N1S', '16.242%', '12.747%', '13.706%'],
        ['8N2S', '16.973%', '15.622%', '16.417%'],
        ['16N1S', '24.631%', '13.479%', '14.379%']], [2.0, 4.2, 4.2, 4.2], y=3.35, row=.60, size=20)
    text(s, .85, 7.2, 14.2, .95, '每格：该 拓扑 × 压力 坐标下八场景等权降幅；判据为 UBCC 平均时延低于 HA-VI。\n共同条件：O3、256 KiB L3、相同输入与根操作完成边界、单向完成语义；7 对负降幅（−0.107% 至 −3.370%）完整保留。', 17)

    s = slide('集成接口与六步流程', 'D3  /  UBCC · EP-RNF · EP-SNF · EPBackend · UBAdapter', '来源：D3 §7；EPBackend 职责见 D1 附录 D.3')
    table(s, ['模块 / 接口', '职责与完成关系'], [
        ['UBCC 目录服务', '读 / 写权限 / Clear / Writeback / Evict：授权、提交与目录生命周期'],
        ['EP-RNF', 'ReadShared / ReadUnique / CleanUnique；snoop immediate / stale 仲裁'],
        ['EP-SNF / EPBackend', '节点内服务请求与 CHI 响应；关联 Recall、写回及跨域完成'],
        ['UBAdapter', '发送、接收、回调、稳定重试；保持 epoch / reqId']], [4.1, 10.5], row=.65, size=19)
    text(s, .8, 5.75, 14.4, .85, '公共字段：消息类型 · 源/目标 node 与 socket · PA · epoch/reqId · 权限/状态\n数据有效性与负载 · target mask 与 Ack', 21, BLUE)
    steps = ['确定拓扑\n与地址映射', '装载 gem5\nUBIO 与参考模型', '选择矩阵\n分配并行资源', '按共同身份\n交换事务事件', '检查数据\n完成与模块状态', '按正式口径\n汇总结论']
    for i, st in enumerate(steps):
        x = .75 + i*2.45
        rect(s, x, 7.05, 2.3, 1.0, LIGHT)
        text(s, x+.1, 7.14, 2.12, .85, str(i+1)+'  '+st, 16, NAVY, True)

    s = slide('三册报告与测试矩阵附件', '交付内容', '来源：D1、D2、D3；测试矩阵表格文档')
    for i, (label, version, detail) in enumerate([
            ('协议体系结构报告', 'D1 · v3_11', '架构与组件、分层目录、一致性语义\n关键路径与方案选择'),
            ('形式化验证与可靠性报告', 'D2 · v3_12', 'TLA+、定向机制、端到端、O3\n多拓扑及传输故障资格矩阵'),
            ('性能验收与集成接口报告', 'D3 · v3_10', '三项指标、计量口径、配对结果\n模块接口与集成流程'),
            ('测试矩阵表格文档', '附件 · v3_15', '逐 TC 场景与状态、各配置 / 运行数值\n编号映射与关联')]):
        x, y = .7+(i % 2)*7.45, 2.15+(i // 2)*2.08
        rect(s, x, y, 7.15, 1.85, LIGHT)
        text(s, x+.22, y+.13, 6.7, .28, version, 12, BLUE, True)
        text(s, x+.22, y+.53, 6.7, .44, label, 23, NAVY, True)
        text(s, x+.22, y+1.08, 6.7, .65, detail, 16, GRAY)
    bullets(s, ['建模层级：逻辑仿真与参考模型，验证协议节点规模与端点能力', '可靠性条件：节点与 Home 持续存活，可恢复传输故障最终解除', '目标硬件与端口级 Switch 微体系结构未建模'], y=6.55, step=.62, size=20)

    s = slide('三项指标达标，验证与集成路径明确', '总结', '来源：D1、D2、D3 交付结论')
    card(s, .75, 2.35, 4.65, '指标 1 · 固定预算的分层目录', '1.795×', 'CAP1 1.515×；附加时延 47.052 cycle')
    card(s, 5.68, 2.35, 4.65, '指标 2 · 适用场景时延', '64.759%', '等权平均降幅，超过 10% 门槛')
    card(s, 10.61, 2.35, 4.65, '指标 3 · 全矩阵等权', '15.016%', 'UBCC 平均时延低于 HA-VI')
    bullets(s, ['体系结构明确：独立全局 MESI、精确目录、ResidentDir 与 H64 Backstore', '验证体系确立：形式化、定向、端到端与故障资格；52/52 故障项通过', '集成路径完整：模块接口、事务身份、完成条件与六步验证流程'], y=4.75, step=1.0, size=25)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output-dir', type=Path, default=Path('/mnt/data2/cgc/fileserver'))
    ap.add_argument('--render', action='store_true')
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    build()
    assert len(prs.slides) == 16
    for s in prs.slides:
        for sh in s.shapes:
            assert sh.left >= 0 and sh.top >= 0
            assert sh.left + sh.width <= prs.slide_width + 10
            assert sh.top + sh.height <= prs.slide_height + 10
    target = args.output_dir / 'UBCC_delivery_overview.pptx'
    prs.save(target)
    if args.render:
        subprocess.run(['soffice', '-env:UserInstallation=file:///tmp/ubcc-ppt-profile',
                        '--headless', '--convert-to', 'pdf', '--outdir', str(args.output_dir),
                        str(target)], check=True)
        import fitz
        doc = fitz.open(str(target.with_suffix('.pdf')))
        assert len(doc) == 16
        review = args.output_dir / 'UBCC_delivery_overview_review'
        review.mkdir(exist_ok=True)
        for i, page in enumerate(doc):
            page.get_pixmap(matrix=fitz.Matrix(1.4, 1.4)).save(str(review / ('page-%02d.png' % (i+1))))
            for block in page.get_text('dict')['blocks']:
                if block['type'] == 0:
                    x0, y0, x1, y1 = block['bbox']
                    assert x0 >= 0 and y0 >= 0 and x1 <= page.rect.width and y1 <= page.rect.height
        (review / 'manifest.json').write_text(json.dumps({'pages': len(doc), 'titles': titles}, ensure_ascii=False, indent=2))
    print(str(target))
    print('\n'.join('%02d %s' % (i+1, t) for i, t in enumerate(titles)))


if __name__ == '__main__':
    main()
