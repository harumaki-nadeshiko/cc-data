"""Extend the existing v3_2 workbook, preserving its source rows and formatting."""
import json
import re
from copy import copy
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from prepare_delivery_v33 import names

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(__import__('os').environ.get('DELIVERABLE_OUT','/out'))
families={228:'提供数据',231:'提供数据',230:'权限获取',232:'权限获取',229:'所有权迁移',234:'所有权迁移',233:'完成与批处理',235:'完成与批处理'}
faults=json.loads((ROOT/'scripts/fault_qualification_matrix.json').read_text())['cases']
actions={'Drop':'LOSS','Delay':'DELAY','Duplicate':'DUP','Reorder':'REORDER'}
def fault_name(c):
    rs=c['fault_rule_records']; acts=list(dict.fromkeys(actions[r['action']] for r in rs))
    objects=list(dict.fromkeys({'ClearReq':'Clear','ClearResp':'ClearAck'}.get(r['message'],r['message']) for r in rs))
    old=c['case_id']
    prefix='PAIR' if old.startswith('q3') else ('MIX' if len(acts)>1 else acts[0])
    if old.startswith('q2'): prefix+='-SEQ'
    base=prefix+'-'+objects[-1 if prefix=='PAIR' else 0]
    suffix=old.split('-',1)[1] if not old.startswith('q1') else ''
    return base+('-'+suffix if suffix else ''), '/'.join(acts), '/'.join(objects)

def main():
    w=openpyxl.load_workbook(OUT/'UBCC_testcase_matrix_v3_2.xlsx')
    ft={}
    for c in faults:
        m=re.search(r'tc(\d+)',c['case_id'])
        if m and c['case_id'].startswith('q1'):ft[int(m[1])]=fault_name(c)[0]
    members=set()
    for ws in w:
        for row in ws:
            for cell in row:
                if isinstance(cell.value,str):
                    cell.value=cell.value.replace('v3_2','v3_3').replace('G1–G5','LOSS/DELAY/DUP/REORDER').replace('核心场景组','全矩阵场景').replace('代表场景组','全矩阵场景')
        if ws.max_column!=17:continue
        ws.cell(1,1,'开发编号(TC###)');ws.cell(1,13,'用例集合');ws.cell(1,14,'关联指标')
        ws.cell(1,18,'可读编号');ws.cell(1,19,'场景类别/路径族')
        for i in range(2,ws.max_row+1):
            raw=str(ws.cell(i,1).value);m=re.search(r'\d+',raw)
            if not m:continue
            tc=int(m[0]); name=names.get(tc,ft.get(tc,''))
            category=families.get(tc,'应用性能' if 142<=tc<=147 else ('容量与附加时延' if tc==131 else ('应用时延' if tc in names else ('传输故障' if tc in ft else ws.cell(i,5).value))))
            ws.cell(i,18,name);ws.cell(i,19,category)
            if tc>=228 and tc<=235:
                ws.cell(i,15,'是；全矩阵每对权重 1/120')
                ws.cell(i,17,'120 对、240 次运行；路径族仅解释机制，不分组计分')
            if ws.title=='全部Testcase':
                for group in re.findall(r'\b[A-Z][A-Z0-9_]+\b',str(ws.cell(i,13).value)):
                    members.add((group,name or raw,raw))
        for col in (18,19):
            ws.cell(1,col)._style=copy(ws.cell(1,17)._style)
            ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width=30
            for row in range(2,ws.max_row+1):
                ws.cell(row,col)._style=copy(ws.cell(row,17)._style)
        ws.auto_filter.ref=f'A1:S{ws.max_row}'
    e=w.create_sheet('证据关联');e.append(['可读编号','指标','阶段','证据职责','开发编号(TC###)'])
    for tc,name in names.items():
        if tc==131 or 142<=tc<=147:
            for stage,role in [('capacity','等效追踪容量'),('Outer','目录溢出附加时延')]:e.append([name,'指标 1',stage,role,f'TC{tc}'])
        if 142<=tc<=147:e.append([name,'指标 2','service','业务服务时延；同一 APP 身份',f'TC{tc}'])
        elif tc in range(135,141) or tc==217:e.append([name,'指标 2','应用操作','中性控制，不聚合' if tc==140 else '适用场景等权时延',f'TC{tc}'])
        elif tc in families:e.append([name,'指标 3','场景主值','全矩阵等权；'+families[tc],f'TC{tc}'])
    f=w.create_sheet('故障资格索引');f.append(['可读编号','故障类型','作用对象','故障结构','拓扑','原始资格 ID','开发编号(TC###)'])
    for c in faults:
        name,act,obj=fault_name(c);p=c['gem5']['params'];old=c['case_id']
        structure='成对' if old.startswith('q3') else ('连续' if old.startswith('q2') else ('组合' if '/' in act else '单次'))
        src=c['compile']['source'];m=re.search(r'tc(\d+)',src);dev='TC'+m[1] if m else ''
        f.append([name,act,obj,structure,f'{p["num_nodes"]}N{p["num_sockets"]}S',old,dev])
        e.append([name,'可靠性','传输故障','数据/权限/幂等/收敛',dev]);members.add(('FAULT_QUALIFICATION',name,dev))
    ms=w.create_sheet('集合成员');ms.append(['集合','编号','开发编号(TC###)'])
    for row in sorted(members):ms.append(row)
    w['说明'].append(['v3_3','编号和计分','APP service 为同一用例阶段；指标 3 全矩阵等权，路径族不计分。'])
    w['说明'].append(['数据来源','b-fix-m1m2-r2-20260927','288/288 PASS；m1m2_bfix_r2_20260927_extract.json'])
    for ws in [e,f,ms]:
        ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
        for cell in ws[1]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='17365D')
        for row in ws:
            for cell in row:cell.alignment=Alignment(vertical='top',wrap_text=True)
        for col in range(1,ws.max_column+1):ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width=32
    target=OUT/'UBCC_testcase_matrix_v3_3.xlsx';w.save(target)
    print(target, '证据关联',e.max_row-1,'集合成员',ms.max_row-1,'故障资格',f.max_row-1)

if __name__=='__main__':main()
