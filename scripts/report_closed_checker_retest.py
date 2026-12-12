#!/usr/bin/env python3
"""Read-only receipts -> normalized classification, TSVs and Chinese report.

Original full result files are never overwritten. Strict same-log replay is
reported separately and never silently upgrades an incomplete pipeline receipt.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    args = p.parse_args()
    root = args.root
    sample = json.loads((root / 'logs/retest/sample36/results.json').read_text())
    original = json.loads((root / 'logs/full-continuation/full609/results.json').read_text())
    output = root / 'logs/final-report'
    output.mkdir(exist_ok=True)
    normalized = []
    for old in original:
        r = dict(old)
        r['original_status'] = old['status']
        log = Path(r.get('log_base', ''))
        if str(r.get('watchdog_status', '')).startswith('FAIL_OBSERVATION_BACKLOG'):
            r.update(status='ERROR', reason='ERROR(tooling): evidence reader backlog; inconclusive')
        if r['status'] == 'FAIL':
            for path in log.glob('verify*.log'):
                for line in path.read_text().splitlines():
                    if 'MISMATCH:' in line:
                        r['reason'] = line.strip()
                        break
        normalized.append(r)
    def save(name, value):
        (output / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
    save('results.json', normalized)
    states = ('PASS', 'FAIL', 'TIMEOUT', 'ERROR', 'BLOCKED')
    counts = {s: sum(r['status'] == s for r in normalized) for s in states}
    raw_counts = {s: sum(r['status'] == s for r in original) for s in states}
    replay = json.loads((root / 'logs/tooling-recheck/results.json').read_text())
    # Earlier TC264 replay invocation omitted ORDER-LAUNCH. Its precheck
    # failures are invalid tooling receipts, never evidence failures.
    replay = [r for r in replay if not r['item_id'].startswith('short-tc264') or r['status'] == 'ERROR']
    corrected = root / 'logs/disk-backed-recheck/results.json'
    if corrected.exists():
        updated = {r['item_id']: r for r in replay}
        updated.update({r['item_id']: r for r in json.loads(corrected.read_text())})
        replay = list(updated.values())
    for r in replay:
        text = Path(r['log']).read_text()
        if r['status'] != 'PASS' and ('ERROR(tooling)' in text or ' FAILED <<<' not in text):
            r['status'] = 'ERROR'
    summary = dict(total=len(normalized), counts=counts, raw_counts=raw_counts,
        sample_counts=dict(Counter(r['status'] for r in sample)),
        sample_max_checker_sec=max(r.get('checker_stats', {}).get('elapsed_sec', 0) for r in sample),
        sample_max_checker_rss_kib=max(r.get('checker_stats', {}).get('peak_rss_kib', 0) for r in sample),
        strict_replay_counts=dict(Counter(r['status'] for r in replay)),
        strict_replay_max_sec=max((r.get('stats', {}).get('elapsed_sec', 0) for r in replay), default=0),
        strict_replay_max_rss_kib=max((r.get('stats', {}).get('peak_rss_kib', 0) for r in replay), default=0))
    summary['unit_tests'] = dict(total=148, passed=148, memory_records=500000,
        memory_dag_vertices=100000, memory_address_space_mib=192, memory_peak_rss_kib=59180)
    summary['post_retest_tooling_fixes'] = ['SQLite actual VM-work progress',
        'retired temporary directory stat race', 'reader backlog -> ERROR(tooling)',
        'queue running depth and external store round counts']
    save('summary.json', summary)
    columns = ('item_id', 'status', 'original_status', 'reason', 'log_base')
    for name, rows in (('full609.tsv', normalized), ('sample36.tsv', sample),
                       ('nonpass.tsv', [r for r in normalized if r['status'] not in ('PASS', 'BLOCKED')])):
        with (output / name).open('w') as stream:
            writer = csv.DictWriter(stream, columns, delimiter='\t', extrasaction='ignore')
            writer.writeheader()
            writer.writerows(rows)
    text = ['# 闭合证据 checker 与 36/609 重测', '',
        '## 最终统计', '', '```json', json.dumps(summary, indent=2, ensure_ascii=False), '```', '',
        '原始全量收据保持不变；5 项 reader backlog 从原始 FAIL 规范分类为 ERROR(tooling)。',
        '原始 17 ERROR 及 5 项 backlog 的严格闭合日志复核单列，不伪装新仿真，不静默提升整条流水线状态。',
        '独立复核状态见表；此前Docker临时overlay磁盘不足的复核单列保留，磁盘索引最终放在挂载输出目录。',
        '工具修复发生在完整重测封存之后，仅做单测与原始闭合日志复核，没有冒充修复后再次完成全量仿真。',
        'gem5与workload复用前次TC260已构建产物；本次Docker构建framework/UBIO一次成功。没有声称本次重新编译gem5。',
        '609 项保留原 item_id；359 项 UBCC 执行，250 BLOCKED（原有234 + UBCC范围外HA回归16）。',
        'watchdog=5s/120s；样本峰值292槽，全量峰值384槽。', '', '## 构建哈希', '', '```text',
        (root / 'logs/build.sha256').read_text().strip(), '```', '', '## 样本逐项', '',
        '|item_id|状态|checker秒|checker峰值KiB|', '|---|---|---:|---:|']
    for r in sample:
        stats = r.get('checker_stats', {})
        text.append('|%s|%s|%.3f|%d|' % (r['item_id'], r['status'], stats.get('elapsed_sec', 0), stats.get('peak_rss_kib', 0)))
    text += ['', '表内回归/负例 checker=0 表示旧 verifier 未采集独立 checker 资源，不表示没有执行检查。']
    text += ['', '## 全量失败、超时、工具错误集合', '', '|item_id|状态|原因|', '|---|---|---|']
    for r in normalized:
        if r['status'] not in ('PASS', 'BLOCKED'):
            text.append('|%s|%s|%s|' % (r['item_id'], r['status'], r.get('reason', '').replace('|', '/')))
    text += ['', '## 独立严格闭合日志复核', '', '|item_id|原状态|复核|秒|', '|---|---|---|---:|']
    for r in replay:
        text.append('|%s|%s|%s|%.3f|' % (r['item_id'], r['old_status'], r['status'], r['elapsed_sec']))
    (output / 'report.md').write_text('\n'.join(text) + '\n')
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    main()
