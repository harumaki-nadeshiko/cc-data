#!/usr/bin/env python3
"""Reproducible UBCC deck, using approved markdown as the sole copy source.

Dependencies: python-pptx, Pillow, PyMuPDF; rendering: LibreOffice and Microsoft
YaHei. Run inside ubcc-doc-evolve:ubuntu20.04, mounting this repository at
/workspace, the fileserver at /output, and YaHei into /usr/local/share/fonts.

  python3 /workspace/scripts/generate_acceptance_deck_ppt.py \
    --content /output/ppt_gemini_final_content.md --output-dir /output --render

Approved PNG figures are embedded with ``add_picture``.  Editable text remains
the authoritative copy layer, while the supplied figures provide the visual
evidence required by the acceptance review.
No report or matrix is read or modified. Shape/page bounds assertions retained
from generate_delivery_overview_ppt.py, with additional fitted-text assertions.
"""
import argparse
import hashlib
import json
import re
import subprocess
import textwrap
import zipfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

FONT = 'Microsoft YaHei'
NAVY, BLUE, TEAL, GOLD = '102A43', '2F80B7', '1B9AAA', 'F4A261'
INK, MUTED, PALE, WHITE, LINE = '20384D', '607789', 'F1F6FA', 'FFFFFF', 'D7E4EC'
GREEN, DEEP_GREEN, SKY = '2E9B68', '196B4A', 'E8F4F3'
PAGE_W, PAGE_H = 16, 9
prs = None
content = None
font_file = None
text_checks = []
titles = []
FIG_DIR = Path(__file__).resolve().parents[1] / 'docs' / 'design' / 'figures'


def rect(s, x, y, w, h, color):
    sh = s.shapes.add_shape(1, Inches(x), Inches(y), Inches(w), Inches(h))
    sh.fill.solid()
    sh.fill.fore_color.rgb = RGBColor.from_string(color)
    sh.line.fill.background()
    sh._element.spPr.append(OxmlElement('a:effectLst'))
    style = sh._element.find('{http://schemas.openxmlformats.org/presentationml/2006/main}style')
    if style is not None:
        sh._element.remove(style)
    return sh


def _tokenize(source):
    """Word tokens with identifiers/numbers/parentheticals kept indivisible."""
    phrases = ('跨节点','一致性','目录目标压力','目录归属节点','请求节点','数据持有者',
               '片上驻留目录','冷目录后备存储','布隆过滤器','阶段验收','时延降幅',
               '附加时延','目录溢出','协议状态','事务世代','等权平均','考核要求',
               '全矩阵','元数据','所有权','共享者','节点内','门槛','状态','容量',
               '缓存','压力','延迟','协议','数据','目录','处理','计算','通过','完成')
    # Numeric class includes ',' so quantities such as 99,293 never split.
    tokens = re.findall('|'.join(map(re.escape, phrases)) + r'|[A-Za-z0-9_.,/%×≥<−+–-]+(?:\s+(?:KiB|KB|cycle))?|.', source)
    merged = []
    for token in tokens:
        if token in '，。；：、）】”' and merged:
            merged[-1] += token
        else:
            merged.append(token)
    # Opening brackets attach to the following token so they never dangle.
    attached = []
    for token in merged:
        if attached and attached[-1] in '（【《':
            attached[-1] += token
        else:
            attached.append(token)
    # Keep short parenthetical groups on one line.
    grouped, i = [], 0
    while i < len(attached):
        if attached[i].startswith('（'):
            buffer, j = '', i
            while j < len(attached):
                buffer += attached[j]
                if '）' in attached[j]:
                    break
                j += 1
            if len(buffer) <= 18:
                grouped.append(buffer); i = j + 1; continue
        grouped.append(attached[i]); i += 1
    return grouped


def wrap(value, size, width, polished=False):
    """Wrap preferring sentence boundaries; never split data or short clauses.

    Break points fall between 。；！？-terminated sentences or between word
    tokens of an over-long sentence, so quantities, units, short parentheticals
    and symmetric clauses stay intact.
    """
    font = ImageFont.truetype(str(font_file), round(size * 4))
    max_width = (width * 72 - 8) * 4 / 1.06
    lines = []
    for source in value.split('\n'):
        limit = max_width - (size * 4 if polished and source.startswith('• ') else 0)
        segments = [s for s in re.split(r'(?<=[。；！？])', source) if s]
        line = ''
        for segment in segments:
            # A clause that fits stays indivisible; a longer one is tokenised.
            pieces = [segment] if font.getlength(segment) <= limit else _tokenize(segment)
            if polished and len(pieces) > 1:
                # Keep a complete parenthetical on one line whenever it fits.
                pieces = [token for part in re.split(r'(（[^）]*）)', segment) if part
                          for token in ([part] if part.startswith('（') and
                                        font.getlength(part) <= limit else _tokenize(part))]
            for piece in pieces:
                if line and font.getlength(line + piece) > limit:
                    lines.append(line.rstrip()); line = ''
                line += piece
        lines.append(line)
    return lines


def text(s, x, y, w, h, value, size=18, color=INK, bold=False,
         align=PP_ALIGN.LEFT, min_size=None, font=None):
    assert w > 0 and h > 0
    min_size = min_size if min_size is not None else max(9.0, size - 3)
    polished = len(prs.slides) in (9, 10, 11, 12)
    if polished:
        # These five pages use fixed type tiers, never per-box shrink-to-fit.
        min_size = size
    while True:
        lines = wrap(str(value), size, w, polished)
        # 1.22 line pitch leaves room for Chinese ascenders/descenders.
        if len(lines) * size * 1.22 + 3.6 <= h * 72:
            break
        size -= 1
        if size < min_size:
            size = min_size
            lines = wrap(str(value), size, w, polished)
            if len(lines) * size * 1.22 + 3.6 > h * 72:
                raise AssertionError((value, size, min_size, w, h))
    box = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = MSO_ANCHOR.TOP
    tf._txBody.bodyPr.set('anchorCtr', '0')
    tf.word_wrap = False
    tf.margin_left = tf.margin_right = Inches(.025)
    tf.margin_top = tf.margin_bottom = Inches(.025)
    indents = []
    for source in str(value).split('\n'):
        count = len(wrap(source, size, w, polished))
        indents.extend([0] + [size if polished and source.startswith('• ') else 0] * (count - 1))
    for i, ln in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = ln
        p.alignment = align
        p.space_after = Pt(0)
        p.line_spacing = Pt(size * 1.22)
        if indents[i]:
            p._p.get_or_add_pPr().set('marL', str(int(Pt(indents[i]))))
        for r in p.runs:
            r.font.name = (font or FONT)
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.color.rgb = RGBColor.from_string(color)
            ea = OxmlElement('a:ea')
            ea.set('typeface', (font or FONT))
            r._r.get_or_add_rPr().append(ea)
    text_checks.append({'page': len(prs.slides), 'text': str(value),
                        'size': size, 'lines': len(lines),
                        'bbox': [x, y, w, h]})
    return box


def base(n, dark=False):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    d = content[n - 1]
    titles.append(d['title'])
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = RGBColor.from_string(NAVY if dark else WHITE)
    if not dark:
        rect(s, .70, .42, .72, .06, GOLD)
        text(s, .70, .74, 14.60, .68, d['title'], 28, NAVY, True, min_size=26)
        text(s, .72, 1.47, 14.56, .43, d['subtitle'], 15, MUTED, min_size=13)
        rect(s, .70, 2.02, 14.60, .018, LINE)
    rect(s, .70, 8.51, 14.60, .014, '365167' if dark else LINE)
    text(s, 14.30, 8.61, 1.0, .24, f'{n:02d} / {len(content)}', 10,
         'ADC4D4' if dark else MUTED, align=PP_ALIGN.RIGHT)
    s.notes_slide.notes_text_frame.text = d['raw']
    return s


def item(s, value, x, y, w, h, size=17, fill=PALE):
    """Card with a semantic lead-in; preserve every source character."""
    rect(s, x, y, w, h, fill)
    # A fine top rule gives cards a deliberate, less-template-like hierarchy.
    rect(s, x+.045, y, w-.045, .025, 'DCEAF1')
    rect(s, x, y, .045, h, TEAL)
    if h >= 1.6 and '：' in value and len(value.split('：', 1)[0]) < 31:
        label, body = value.split('：', 1)
        body = body.lstrip()
        text(s, x+.16, y+.12, w-.32, .42, label+'：', min(size,20), BLUE, True,
             min_size=min(size,20)-1)
        text(s, x+.16, y+.61, w-.32, h-.72, body, size, min_size=size-1)
    else:
        box = text(s, x+.16, y+.12, w-.32, h-.24, value, size, min_size=size-1)
        # Emphasize a short semantic lead-in even in compact cards.
        lead = value.split('：', 1)[0] if '：' in value else ''
        if lead and len(lead) < 32:
            remaining = len(lead)
            for paragraph in box.text_frame.paragraphs:
                value_line = paragraph.text
                if remaining <= 0:
                    break
                paragraph.clear()
                for txt, strong in ((value_line[:remaining], True), (value_line[remaining:], False)):
                    run = paragraph.add_run(); run.text = txt
                    run.font.name = FONT; run.font.size = Pt(size)
                    run.font.bold = strong
                    run.font.color.rgb = RGBColor.from_string(BLUE if strong else INK)
                remaining -= len(value_line)


def metric_card(s, x, y, w, h, label, value, detail):
    """Overview card with an emphasised headline value."""
    rect(s, x, y, w, h, PALE)
    rect(s, x, y, .045, h, TEAL)
    text(s, x+.18, y+.12, w-.36, .34, label, 15, BLUE, True, min_size=14)
    text(s, x+.18, y+.50, w-.36, .72, value, 30, NAVY, True, min_size=24)
    text(s, x+.18, y+h-.64, w-.36, .52, detail, 12, INK, min_size=11)


def note(s, value, y=7.83, h=.49, size=11):
    text(s, .72, y, 14.56, h, value, size, MUTED, min_size=size-.5)


def picture(s, filename, x, y, w=None, h=None):
    """Fit and center a PNG inside its own bounded region without distortion."""
    path = FIG_DIR / filename
    assert path.exists(), path
    with Image.open(path) as im:
        iw, ih = im.size
    if w is None and h is None:
        raise ValueError('picture needs width or height')
    if w is None:
        w = h * iw / ih
    elif h is None:
        h = w * ih / iw
    else:
        scale = min(w / iw, h / ih)
        x += (w - iw * scale) / 2
        y += (h - ih * scale) / 2
        w, h = iw * scale, ih * scale
    avail_w = max(0.5, PAGE_W - x - 0.3)
    avail_h = max(0.5, PAGE_H - y - 0.3)
    scale = min(1.0, avail_w / w, avail_h / h)
    w *= scale
    h *= scale
    assert x >= 0 and y >= 0 and x + w <= PAGE_W and y + h <= PAGE_H, (filename, x, y, w, h)
    return s.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))


def heading(s, x, y, w, value, size=16):
    """Section heading outside a card: navy text with a short gold tick."""
    rect(s, x, y+.07, .18, .05, GOLD)
    text(s, x+.28, y, w-.28, .40, value, size, NAVY, True, min_size=size-1)


def stack(s, x, w, a, top=2.28, bottom=8.30, body=15):
    """Lay a column of heading/body cards with a clear two-level hierarchy.

    Section headings sit outside the cards (navy text with a gold tick);
    body cards carry a blue lead-in label at a strictly lower level.  The
    column is distributed so the free space above the first card equals the
    free space below the last card.
    """
    avail = bottom - top
    for head, gap in ((16, .13), (15.5, .11), (15, .10), (14.5, .08), (14, .06)):
        heights = []
        for v in a:
            size = head if v.endswith('：') else body
            lines = len(wrap(v, size, w - .36))
            heights.append(max(.40, lines * size * 1.22 / 72 + (.18 if v.endswith('：') else .17)))
        total = sum(heights) + gap * (len(a) - 1)
        if total <= avail:
            break
    else:
        raise AssertionError(('column overflow', x, total, avail))
    slot = (avail - total) / (len(a) + 1)
    y = top + slot
    for v, h in zip(a, heights):
        heading = v.endswith('：')
        if heading:
            rect(s, x, y + .07, .18, .05, GOLD)
            text(s, x + .28, y, w - .28, h, v, head, NAVY, True, min_size=head - 1)
        else:
            rect(s, x, y, w, h, PALE)
            box = text(s, x + .16, y + .035, w - .32, h - .045, v, body, INK,
                       min_size=body - 1)
            if '：' in v:
                p = box.text_frame.paragraphs[0]; line = p.text
                if '：' in line:
                    label, rest = line.split('：', 1); p.clear()
                    for val, strong in ((label + '：', True), (rest, False)):
                        r = p.add_run(); r.text = val; r.font.name = FONT
                        r.font.size = Pt(body); r.font.bold = strong
                        r.font.color.rgb = RGBColor.from_string(BLUE if strong else INK)
        y += h + gap + slot


def make_metric_figure(output_dir, metric):
    """Create the requested 15-coordinate reduction chart from the approved page-13 table."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    font_manager.fontManager.addfont(str(font_file))
    plt.rcParams['font.family'] = font_manager.FontProperties(fname=str(font_file)).get_name()
    if metric == 3:
        values = [float(v.rstrip('%')) for row in content[12]['table'][1:] for v in row[1:]]
        labels = ['3N1S\nP0', '3N1S\nP50', '3N1S\nP100', '3N2S\nP0', '3N2S\nP50', '3N2S\nP100', '8N1S\nP0', '8N1S\nP50', '8N1S\nP100', '8N2S\nP0', '8N2S\nP50', '8N2S\nP100', '16N1S\nP0', '16N1S\nP50', '16N1S\nP100']
        threshold, title, outname = 15.016, '指标 3｜L3 压力坐标（P0 / P50 / P100）', 'ubcc-metric3-matrix-reductions.png'
    elif metric == 1:
        values = [float(row[1].rstrip('×')) for row in content[9]['table'][1:] if not row[0].startswith('基准项')]
        labels = ['在线事务\n处理', '索引页\n检索', '预写\n日志', '无服务器\n计算', '大规模\n图计算', '在线特征\n存储', '合并\n均值']
        threshold, title, outname = 1.5, '指标 1｜目录目标压力（P175 / P200）容量比', 'ubcc-metric1-extension-matrix.png'
    elif metric == 2:
        values = [float(row[3].rstrip('%').replace('−', '-')) for row in content[10]['table'][1:]]
        labels = ['共享者\n重访', '独占\n写', '新请求者\n读取', '脏数据\n交接', '混合\n批处理', '目录\n批处理']
        threshold, title, outname = 10, '指标 2｜目录目标压力（P175 / P200）场景降幅', 'ubcc-metric2-reductions.png'
    else:
        values = [float(row[3].rstrip('%')) for row in content[11]['table'][1:]]
        labels = ['在线事务\n处理', '大规模索引\n页检索', '预写日志\n持久化', '无服务器\n计算', '大规模图\n计算迭代', '在线特征\n存储提取']
        threshold, title, outname = 10, '指标 2 应用服务｜目录目标压力（P175 / P200）', 'ubcc-tc142-147-applications.png'
    out = output_dir / outname
    # Palette kept identical to the deck: BLUE data bars, TEAL highlight,
    # GOLD dashed threshold, NAVY/MUTED text and hairlines.
    fig, ax = plt.subplots(figsize=(12.4, 4.8), dpi=180)
    fig.patch.set_facecolor('white')
    colors = ['#2F80B7' if v >= 0 else '#9DB2BE' for v in values]
    if metric == 3:
        colors[values.index(max(values))] = '#1B9AAA'
    bars = ax.bar(range(len(values)), values, color=colors, width=.68, zorder=3)
    ax.axhline(threshold, color='#F4A261', linestyle='--', linewidth=1.8, zorder=4,
               label=('全矩阵均值 ' if metric == 3 else '门槛 ') + f'{threshold:g}' + ('×' if metric == 1 else '%'))
    ax.set_xticks(range(len(values)), labels, fontsize=11 if metric == 3 else 13)
    ax.set_ylabel('容量比（×）' if metric == 1 else '时延降幅（%）', fontsize=12, color='#607789')
    ax.set_title(title, fontsize=15, color='#102A43', pad=10, weight='bold')
    ax.grid(axis='y', color='#D7E4EC', alpha=.9)
    ax.set_axisbelow(True)
    ax.tick_params(axis='both', colors='#607789', length=0)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    for side in ('left', 'bottom'):
        ax.spines[side].set_color('#D7E4EC')
    legend = ax.legend(loc='upper right', frameon=False, fontsize=11)
    for label in legend.get_texts():
        label.set_color('#607789')
    ax.set_ylim(min(values)-10 if min(values)<0 else 0, max(values)*1.30)
    for bar, value in zip(bars, values):
        offset = .045 if metric == 1 else .9
        ax.text(bar.get_x() + bar.get_width()/2, value + (offset if value >= 0 else -offset), f'{value:.3f}' + ('×' if metric == 1 else '%'),
                ha='center', va='bottom' if value >= 0 else 'top', fontsize=12,
                rotation=90 if metric == 3 else 0, color='#20384D')
    fig.tight_layout()
    fig.savefig(out, facecolor='white', bbox_inches='tight')
    plt.close(fig)
    return out


make_metric3_figure = lambda output_dir: make_metric_figure(output_dir, 3)


def make_protocol_family_figure(output_dir):
    """State-family and global-directory comparison for page 3 (portrait)."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    font_manager.fontManager.addfont(str(font_file))
    plt.rcParams['font.family'] = font_manager.FontProperties(fname=str(font_file)).get_name()

    def wrp(text, width):
        return '\n'.join(textwrap.wrap(text, width, break_long_words=False, break_on_hyphens=False))

    state_cols = ['状态集合', '直接表达', '关键取舍', '位宽', '选型']
    state_rows = [
        ['VI', '有效 / 无效', wrp('需额外机制定位写者、共享者与脏数据源', 13), '≥1 bit', ''],
        ['MSI', wrp('单一 Modified owner 与 Shared', 14), wrp('单一干净副本写入仍需 S→M 升级', 13), '≥2 bit', ''],
        ['MESI', '增加 Exclusive', wrp('私有读后写可本地 E→M，减少一次全局升级', 13), '≥2 bit', '✔'],
        ['MOESI', '增加 Owned', wrp('脏共享读由 O 提供数据，减少回写后再读', 13), '≥3 bit', ''],
        ['MESIF', '增加 Forward', wrp('多 sharer 读由 F 定点提供数据', 13), '≥3 bit', ''],
    ]
    scheme_cols = ['全局目录方案', '优势', '约束 / 代价', '选型']
    scheme_rows = [
        [wrp('系统级 CHI HN-F 全局目录', 11), '原生 CHI，数据路径短', '受 CHI 状态与事务位宽约束', ''],
        [wrp('全局 MESI 目录\n+ 边界协议转换', 11), '2-bit 状态，提交点清晰', '边界映射与 Home 中转', '采用'],
    ]

    fig = plt.figure(figsize=(8.6, 9.2), dpi=170)
    fig.patch.set_facecolor('white')
    fig.text(.5, .975, '协议族与全局目录方案对比', ha='center', va='top',
             fontsize=18, weight='bold', color='#102A43')

    def draw_table(rect, title, cols, rows, highlight, widths, scale, size):
        ax = fig.add_axes(rect); ax.axis('off')
        ax.set_title(title, fontsize=13.5, color='#2F80B7', weight='bold', loc='left', pad=8)
        table = ax.table(cellText=rows, colLabels=cols, cellLoc='left', loc='upper left',
                         colWidths=widths)
        table.auto_set_font_size(False); table.set_fontsize(size); table.scale(1, scale)
        for (r, c), cell in table.get_celld().items():
            cell.set_edgecolor('#FFFFFF'); cell.set_linewidth(1.2)
            if r == 0:
                cell.set_facecolor('#102A43'); t = cell.get_text()
                t.set_color('white'); t.set_weight('bold'); t.set_fontsize(size + .5)
            else:
                hi = (r == highlight)
                cell.set_facecolor('#E8F4F3' if hi else ('#F8FAFC' if r % 2 else '#FFFFFF'))
                t = cell.get_text(); t.set_color('#102A43' if hi else '#20384D')
                if hi and c == len(cols) - 1:
                    t.set_color('#1B9AAA'); t.set_weight('bold')
        return ax

    draw_table([.05, .56, .90, .34], 'A｜状态族对比与选型', state_cols, state_rows, 3,
               [.13, .20, .43, .12, .12], 3.2, 11.5)
    draw_table([.05, .07, .90, .37], 'B｜全局目录方案对比', scheme_cols, scheme_rows, 2,
               [.20, .28, .40, .12], 4.6, 10.5)

    out = output_dir / 'ubcc-protocol-family-selection.png'
    fig.savefig(out, facecolor='white', bbox_inches='tight')
    plt.close(fig)
    return out



def table(s, data, x, y, widths, row=.55, size=17, heat=False):
    for i, cells in enumerate(data):
        xx = x
        for j, (cell, width) in enumerate(zip(cells, widths)):
            fill = NAVY if i == 0 else (PALE if i % 2 else 'F8FAFC')
            if heat and i and j:
                v = float(cell.rstrip('%'))
                alpha = (v-10)/19
                a, b = (238, 247, 247), (97, 173, 174)
                fill = ''.join(f'{round(a[k]+alpha*(b[k]-a[k])):02X}' for k in range(3))
            rect(s, xx, y+i*row, width-.025, row-.025, fill)
            text(s, xx+.13, y+i*row+.08, width-.26, row-.15,
                 cell, size, WHITE if i == 0 else INK,
                 i == 0 or j > 0, PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER,
                 min_size=size-1)
            xx += width


def p3_table(s, title, data, x, y, widths, row, size, highlight_row=None, highlight_col=None):
    """Native PowerPoint table with a title, per-cell wrapping and a picked row/column."""
    text(s, x, y, sum(widths), .3, title, 13, BLUE, True, min_size=12)
    for i, cells in enumerate(data):
        xx = x
        for j, cell in enumerate(cells):
            width = widths[j]
            if i == 0:
                fill = NAVY
            elif highlight_row is not None and i - 1 == highlight_row:
                fill = SKY
            elif highlight_col is not None and j == highlight_col:
                fill = SKY
            else:
                fill = PALE if i % 2 else 'F8FAFC'
            rect(s, xx+.015, y+.36+i*row+.015, width-.03, row-.03, fill)
            accent = i > 0 and highlight_row is not None and i - 1 == highlight_row and j == len(cells)-1
            text(s, xx+.10, y+.36+i*row+.06, width-.20, row-.12, cell, size,
                 WHITE if i == 0 else (DEEP_GREEN if accent else INK),
                 i == 0 or accent or (highlight_col is not None and j == highlight_col),
                 PP_ALIGN.LEFT if j < len(cells)-1 else PP_ALIGN.CENTER,
                 min_size=size-1, font=('DejaVu Sans' if cell=='✔' else None))
            xx += width


def rich(s, x, y, w, h, lines, align=PP_ALIGN.LEFT):
    box=s.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
    tf=box.text_frame; tf.auto_size=MSO_AUTO_SIZE.NONE; tf.word_wrap=True
    tf.margin_left=tf.margin_right=Inches(.04); tf.margin_top=tf.margin_bottom=Inches(.02)
    for i,segs in enumerate(lines):
        p=tf.paragraphs[0] if i==0 else tf.add_paragraph()
        p.alignment=align; p.space_after=Pt(1.5)
        for txt,size,color,bold in segs:
            r=p.add_run(); r.text=txt
            r.font.name=FONT; r.font.size=Pt(size); r.font.bold=bold
            r.font.color.rgb=RGBColor.from_string(color)
            ea=OxmlElement('a:ea'); ea.set('typeface',FONT); r._r.get_or_add_rPr().append(ea)
    return box

def parse(path):
    result = []
    for chunk in re.split(r'^## 第 \d+ 页[^\n]*\n', path.read_text(), flags=re.M)[1:]:
        title = re.search(r'\*\*标题\*\*：([^\n]+)', chunk).group(1)
        subtitle = re.search(r'\*\*副标题(?:/正文)?\*\*：([^\n]+)', chunk).group(1)
        items, grid = [], []
        for ln in chunk.splitlines():
            bullet = re.match(r'\s+[•·]\s*(.+)', ln)
            if bullet and items:
                items[-1] += '\n• ' + bullet.group(1).strip()
            elif re.match(r'\s*- ', ln):
                items.append(re.sub(r'^\s*- ', '', ln))
            if ln.lstrip().startswith('|') and not re.match(r'\s*\|[- :|]+\|', ln):
                grid.append([c.strip() for c in ln.strip().strip('|').split('|')])
        result.append(dict(title=title, subtitle=subtitle, items=items, table=grid, raw=chunk))
    assert len(result) == 15
    return result


def legacy_build():
    # All labels below are sourced verbatim from the approved text, not reports.
    s = base(1, True)
    rect(s, 11.7, .8, 3.0, .035, GOLD)
    # Abstract linked-node motif, deliberately without extra textual content.
    for x,y in [(12.1,2.5),(13.8,3.6),(11.9,5.3)]:
        rect(s,x,y,1.1,1.1,'21475F'); rect(s,x+.18,y+.18,.74,.74,'34778E')
    rect(s,12.6,3.6,.04,1.7,TEAL); rect(s,12.65,4.1,1.2,.04,TEAL)
    text(s,.85,1.48,10.6,2.15,'UBCC 跨节点缓存一致性系统\n阶段验收汇报',38,WHITE,True)
    rect(s,.9,4.02,.8,.06,GOLD)
    text(s,.87,4.45,10.65,1.0,content[0]['subtitle'],24,'C9DCE8')
    text(s,.9,6.42,13.9,.95,content[0]['items'][0],16,'C9DCE8')
    text(s,.9,7.8,5,.35,content[0]['items'][1],16,WHITE)

    s = base(2); a=content[1]['items']
    for i in range(3): item(s,a[i],.7+i*4.94,2.29,4.67,2.16,17)
    for i in range(3): item(s,a[i+3],.7+i*4.94,4.73,4.67,1.67,18)
    text(s,.86,6.77,14.2,.65,a[6],21,TEAL,True)

    s=base(3); a=content[2]['items']
    picture(s,'ubcc-path-central-vs-direct.png',.7,2.2,6.35,3.75)
    text(s,7.35,2.2,7.0,.35,a[0],16,BLUE,True)
    item(s,a[1],7.35,2.72,7.0,1.42,15)
    item(s,a[2],7.35,4.34,7.0,1.42,15)
    rect(s,.7,6.18,14.57,.78,NAVY)
    text(s,.91,6.29,14.12,.58,a[3],17,WHITE)
    text(s,.78,7.08,14.3,.38,a[4],14,MUTED)
    text(s,.75,7.52,6,.3,a[5],15,BLUE,True)
    for i in range(3): item(s,a[i+6],.7+i*4.94,7.84,4.67,.55,12)

    s=base(4); a=content[3]['items']
    picture(s,'ubcc-system-architecture.png',.7,2.2,7.15,3.35)
    picture(s,'gem5-ruby-controller-relationships.png',8.12,2.2,7.15,3.35)
    text(s,.76,5.7,14.2,.3,a[0],14,BLUE,True)
    for i in range(2): item(s,a[i+1],.7+i*7.42,6.05,7.15,.72,12)
    text(s,.76,6.88,14.2,.3,a[3],13,BLUE,True)
    for i in range(4): item(s,a[4+i],.7+i*3.71,7.26,3.44,.86,11)
    note(s,a[8],8.22,.26,10)

    s=base(5); a=content[4]['items']
    picture(s,'ubcc-metadata-fanout-scaling.png',.7,2.25,8.35,4.35)
    text(s,9.35,2.24,5.9,1.0,a[0],15,BLUE)
    text(s,9.35,3.4,5.92,.36,a[1],15,BLUE,True)
    item(s,a[2],9.35,3.92,5.92,.96,14)
    item(s,a[3],9.35,5.08,5.92,1.34,14)
    text(s,.76,6.65,14.4,.32,a[4],15,BLUE,True)
    for i in range(3): item(s,a[5+i],.7+i*4.94,7.1,4.67,.94,12)
    note(s,a[8],8.16,.31,12)

    s=base(6); a=content[5]['items']
    picture(s,'ubcc-protocol-paths.png',.7,2.18,7.15,3.35)
    picture(s,'ubcc-naive-vs-ubcc-v3_6.png',8.12,2.18,7.15,3.35)
    text(s,.78,5.65,14.4,.36,a[0],13,BLUE)
    item(s,a[1],.7,6.06,14.57,.62,12)
    text(s,.78,6.79,14,.3,a[2],13,BLUE,True)
    for i in range(3): item(s,a[3+i],.7+i*4.94,7.16,4.67,.82,10)
    note(s,a[6],8.08,.38,10)

    s=base(7); a=content[6]['items']
    picture(s,'ubcc-verification-stack.png',.7,2.25,7.05)
    rect(s,8.05,2.28,7.22,.74,NAVY)
    text(s,8.25,2.43,6.8,.42,a[0],15,WHITE)
    item(s,a[1],8.05,3.28,7.22,2.2,14)
    item(s,a[2],8.05,5.72,7.22,1.54,13)
    item(s,a[3],.7,7.5,14.57,.8,14)

    s=base(8); a=content[7]['items']
    text(s,.77,2.24,14.4,.72,a[0],19,BLUE)
    text(s,.77,3.08,14.4,.38,a[1],18,BLUE,True)
    for i in range(4): item(s,a[2+i],.7+(i%2)*7.42,3.65+(i//2)*1.66,7.15,1.43,18)
    rect(s,.7,7.19,14.57,1.05,NAVY)
    text(s,.94,7.4,14.07,.7,a[6],19,WHITE)

    s=base(9); a=content[8]['items']
    rect(s,.7,2.22,14.57,.72,NAVY)
    text(s,.94,2.39,14.05,.35,'评测边界｜统一配置、统一口径、统一矩阵',16,WHITE,True)
    item(s,a[0],.7,3.18,14.57,1.1,15)
    text(s,.78,4.52,14.2,.32,a[1],16,BLUE,True)
    for i in range(4):
        item(s,a[2+i],.7+(i%2)*7.42,4.98+(i//2)*1.05,7.15,.82,14)
    rect(s,.7,7.12,14.57,.92,SKY)
    text(s,.92,7.22,14.15,.22,a[6],11,DEEP_GREEN,True)
    text(s,.92,7.47,14.15,.22,'；'.join(a[7:]),11,DEEP_GREEN)

    s=base(10); a=content[9]['items']
    picture(s,'ubcc-metric1-extension-matrix.png',.7,2.2,9.0,3.25)
    item(s,a[0],.7,5.8,9.0,1.35,16)
    item(s,a[1],9.92,2.24,5.35,1.72,15)
    text(s,9.95,4.16,5.2,.7,a[2],14,MUTED)
    table(s,content[9]['table'],9.9,4.98,[2.2,1.35,1.75],.35,11)
    note(s,a[3],7.92,.42,12)

    s=base(11); a=content[10]['items']
    picture(s,'ubcc-metric2-reductions.png',.7,2.18,8.7,4.45)
    text(s,9.62,2.24,5.6,.4,a[0],14,BLUE)
    text(s,9.62,2.82,5.4,.34,a[1],14,BLUE,True)
    table(s,content[10]['table'],9.58,3.3,[3.7,1.9],.43,11)
    item(s,a[3],.7,7.18,14.57,.78,13)
    note(s,a[2],7.99,.24,10)

    s=base(12); a=content[11]['items']
    picture(s,'ubcc-tc142-147-applications.png',.7,2.2,9.3,4.65)
    text(s,10.28,2.24,4.98,.4,a[0],14,BLUE)
    table(s,content[11]['table'],10.22,2.92,[3.35,1.58],.49,11)
    item(s,a[1],.7,7.18,14.57,.74,14)

    s=base(13); a=content[12]['items']
    text(s,.78,2.25,14.4,.44,a[0],18,BLUE)
    text(s,.78,2.97,14.4,.74,a[1],21,TEAL,True)
    text(s,.78,3.91,14.4,.38,a[2],17,BLUE,True)
    # The chart is the primary visual evidence; retain the compact table beside
    # it so every authoritative coordinate remains searchable/editable.
    picture(s,metric3_path,.7,4.28,9.15,3.45)
    table(s,content[12]['table'],10.05,4.34,[1.18,1.48,1.48,1.48],.39,11,True)
    # Explicitly one neutral line, all 15 coordinates remain positive.
    note(s,a[3],7.86,.3,10.5)

    s=base(14)
    data=content[13]['table']
    table(s,data,.7,2.33,[5.25,3.53,3.55,2.26],.56,16)
    for i in range(1,len(data)):
        yy=2.33+i*.56
        rect(s,13.03,yy,2.235,.535,'E8F5EE')
        text(s,13.15,yy+.11,2.0,.30,'✓ 通过',16,DEEP_GREEN,True,PP_ALIGN.CENTER)
    rect(s,.7,7.41,14.57,.76,NAVY)
    text(s,.94,7.57,14.1,.44,content[13]['items'][0],19,WHITE,True)

    s=base(15,True)
    rect(s,7.44,2.7,1.1,.06,GOLD)
    text(s,1.0,3.26,14.0,1.08,content[14]['title'],52,WHITE,True,PP_ALIGN.CENTER)
    text(s,1.0,4.85,14.0,.65,content[14]['subtitle'],27,'C9DCE8',align=PP_ALIGN.CENTER)


def build():
    """Fifteen-page layout; the approved copy remains editable throughout."""
    def dark_art(s):
        for i in range(7):
            sh = s.shapes.add_shape(9, Inches(9.4+i*.3), Inches(1.0+i*.27), Inches(4.3), Inches(4.3))
            sh.fill.background(); sh.line.color.rgb=RGBColor.from_string('23485D')
            sh.line.width=Pt(1)
        rect(s,1,1.0,.9,.055,GOLD)
        rect(s,1,1.16,.45,.035,TEAL)
    s=base(1,True); dark_art(s)
    text(s,1,2.05,13.8,1.8,'UBCC 跨节点缓存一致性系统\n阶段验收汇报',36,WHITE,True)
    text(s,1,4.35,12.8,1.0,content[0]['subtitle'],24,'BCD4E1')
    text(s,1,6.35,13.7,1,content[0]['items'][0],17,'BCD4E1')
    text(s,1,7.75,5,.4,content[0]['items'][1],17,WHITE)
    s=base(2); a=content[1]['items']
    for i in range(3): item(s,a[i],.7+4.94*i,2.3,4.67,2.45,16)
    for i in range(3):
        label,value,detail=(re.split(r'  ',a[3+i])+['',''])[:3]
        metric_card(s,.7+4.94*i,4.95,4.67,2.25,label,value,detail)
    # Technical pages: generous figure columns, consistent 15pt body copy.
    # Page 3: protocol-family / directory-scheme comparison as native tables
    # (left), with the challenge -> cost model -> decisions copy on the right.
    s=base(3); a=content[2]['items']
    p3_table(s, 'A｜状态族对比与选型', [
        ['状态集合', '直接表达', '关键取舍', '位宽', '选型'],
        ['VI', '有效 / 无效', '需额外机制定位写者、共享者与脏数据源', '≥1 bit', ''],
        ['MSI', '单 owner 与 Shared 集合', '单一干净副本写入仍需 S→M 升级', '≥2 bit', ''],
        ['MESI', '增加 Exclusive', '私有读后写可本地 E→M，减少一次全局升级', '≥2 bit', '✔'],
        ['MOESI', '增加 Owned', '脏共享读由 O 提供数据，减少回写后再读', '≥3 bit', ''],
        ['MESIF', '增加 Forward', '多 sharer 读由 F 定点提供数据', '≥3 bit', ''],
    ], .7, 2.16, [1.0, 1.6, 2.63, .72, .85], .52, 10, highlight_row=2)
    p3_table(s, 'B｜全局目录方案：本方案（Inner CHI + Outer MESI） vs 候选（系统级 CHI HN-F）', [
        ['对比维度', '本方案', '候选方案'],
        ['存储', '2-bit 状态 + sharer 位图', '沿用 CHI 状态与事务字段'],
        ['时延', '边界映射 + Home 中转', '原生 CHI，数据路径短'],
        ['流量', '精确 sharer，只发真实副本', '取决于目录过滤精度'],
        ['提交点', '稳定态即 I/S/E/M，明确', '受 CHI 实现约束'],
        ['可实施性', '复用现有 CHI，可落地', '需自建多节点 CHI fabric'],
    ], .7, 5.72, [1.05, 2.72, 2.93], .4, 11, highlight_col=1)
    stack(s, 7.8, 7.2, a, body=12)
    specs={4:('ubcc-system-architecture.png',6.5),
           5:('ubcc-metadata-fanout-scaling.png',7.4),
           6:('ubcc-two-phase-commit.png',6.2),
           7:('ubcc-verification-stack.png',6.6)}
    for n,(fig,fw) in specs.items():
        s=base(n); a=content[n-1]['items']
        if n == 4:
            # Two complementary views: multi-node organisation (top) and the
            # single-node EP <-> CHI boundary wiring (bottom).
            picture(s,'ubcc-system-architecture.png',.55,2.20,6.8,2.96)
            rect(s,1.70,5.245,4.50,.014,LINE)
            picture(s,'gem5-ruby-controller-relationships.png',.55,5.38,6.8,2.95)
        elif n == 6:
            # Editable, high-resolution replacement for the old bitmap state loop.
            for k,(label,detail) in enumerate((('申请 / Request','请求节点 → 目录归属节点'),
                                              ('授权 / Grant','冲突校验 → 授权与数据返回'),
                                              ('本地完成 / Clear','请求节点完成 → 上报提交确认'),
                                              ('确认 / ClearAck','目录回复 → 释放事务上下文'))):
                yy=2.45+k*1.4
                rect(s,.9,yy,5.6,1.02,PALE)
                text(s,1.12,yy+.12,5.1,.38,label,19,BLUE,True)
                text(s,1.12,yy+.58,5.1,.31,detail,15)
                if k<3:text(s,3.35,yy+1.03,.6,.38,'↓',19,TEAL,True,PP_ALIGN.CENTER)
        else:
            picture(s,fig,.7,2.25,fw,5.95)
        x=.7+fw+.3; w=15.3-x
        # Headings sit outside the cards (navy + gold tick); body labels stay
        # blue inside pale cards, so the two levels read as distinct.
        stack(s, x, w, a, body=(12 if n == 3 else (13 if n == 4 else (14 if n == 5 else (12.5 if n == 7 else 15)))))
    s=base(8);a=content[7]['items']
    item(s,a[0],.7,2.25,14.57,.75,13)
    heading(s,.70,3.05,14.57,a[1])
    for i in range(4):item(s,a[2+i],.7+(i%2)*7.42,3.45+(i//2)*.95,7.15,.86,12.5)
    item(s,a[6],.7,5.4,7.15,2.1,12.5)
    item(s,a[7],8.12,5.4,7.15,2.1,12.5)
    item(s,a[8],.7,7.6,14.57,.6,13.5,SKY)
    s=base(9);a=content[8]['items']
    item(s,a[0],.7,2.22,14.6,.78,13)
    heading(s,.70,3.18,7.0,a[1])
    item(s,a[2],.7,3.62,7.15,.85,13)
    item(s,a[3],.7,4.57,7.15,1.1,13,SKY)
    item(s,a[4],.7,5.77,7.15,.78,13)
    heading(s,8.12,3.18,7.0,a[5])
    for i,v in enumerate(a[6:11]):item(s,v,8.12,3.62+i*.6,7.18,.52,13)
    item(s,a[11],.7,6.76,14.6,1.4,13)
    for n,filename in ((10,'ubcc-metric1-extension-matrix.png'),(11,'ubcc-metric2-reductions.png'),(12,'ubcc-tc142-147-applications.png')):
        s=base(n);a=content[n-1]['items']
        if n==11:
            picture(s,metric3_path.parent/filename,.7,2.75,8.7,4.0)
        else:
            picture(s,metric3_path.parent/filename,.7,2.35,8.7,3.8)
        data=content[n-1]['table']
        widths=[2.3,1.2,2.1] if n==10 else ([1.9,1.3,1.2,1.2] if n==11 else [2.0,1.1,1.1,1.4])
        if n==11:
            table(s,data,9.7,3.05,widths,.54,12)
        elif n==10:
            table(s,data,9.7,2.98,widths,.49,12)
        else:
            table(s,data,9.7,2.5,widths,.62,12)
        if n==10:
            text(s,9.7,2.22,5.6,.64,a[1],13,BLUE,True,min_size=13)
            text(s,.7,6.18,8.7,.6,a[0],13,INK)
            note(s,a[2],7.62,.27,11)
            note(s,a[3],7.96,.44,11)
        elif n==11:
            text(s,.7,2.22,14.6,.38,a[0],13,INK)
            heading(s,9.7,2.63,5.6,a[1],13)
            item(s,a[3],.7,7.08,14.6,.6,13)
            note(s,a[2],7.9,.44,11)
        else:
            text(s,.7,6.95,14.6,.4,a[0],13,BLUE,True)
            item(s,a[2],.7,7.42,14.6,.6,13,SKY)
            note(s,a[1],8.12,.27,11)
    s=base(13);a=content[12]['items']; data=content[12]['table']
    item(s,a[0],.7,2.22,14.6,.64,17,SKY)
    for gname,i0,i1,x in (('基础组',1,5,.7),('复合组',5,9,5.66),('机制组',9,14,10.62)):
        heading(s,x,2.98,4.68,gname,14)
        table(s,[data[0]]+data[i0:i1],x,3.40,[1.98,1.04,1.04,.645],.43,10)
        # Equal-height table regions without introducing empty data rows.
        rect(s,x,6.02,4.68,.018,LINE)
    rect(s,.7,6.20,14.6,1.68,PALE)
    rect(s,.745,6.20,14.555,.025,'DCEAF1')
    rect(s,.7,6.20,.045,1.68,TEAL)
    TH=['理论归因｜差异来自状态表达与权限复用，集中于 home / 目录服务阶段：',
        '① 所有权保持：MESI 持 E/M 后写命中在本节点完成；HA 方案每次写重取唯一权限 —— 保留独占写 +95.8%。',
        '② 同址热读排队：Home 对同址请求的排队与串行更少 —— 同址热读 +62.0%、热点读写 +17.2%。',
        '③ 批内权限与目录复用：按批复用、摊薄每笔开销 —— 目录/键值批处理 +22.9%。',
        '④ 脏位与共享关系：目录直接给出数据责任、共享可跨访问复用 —— 干净共享 +18.2%、已有共享者再读 +22.1%。']
    rows=[[('理论归因',13,BLUE,True),('｜差异来自状态表达与权限复用，集中于 home / 目录服务阶段：',12.5,INK,True)]]
    for ln in TH[1:]:
        lab,rest=ln.split('：',1)
        mech,metric=rest.rsplit(' —— ',1)
        rows.append([(lab+'：',10.5,TEAL,True),(mech,10.5,INK,False),(' —— '+metric,10.5,DEEP_GREEN,True)])
    # Fixed row pitch and a shared metric column; retain every source character.
    boxes=[rich(s,.94,6.36,14.12,.28,rows[:1])]
    for i,row in enumerate(rows[1:]):
        yy=6.77+i*.24
        boxes.append(rich(s,.94,yy,9.55,.23,[row[:2]]))
        boxes.append(rich(s,10.49,yy,4.57,.23,[row[2:]]))
    for box in boxes:
        tf=box.text_frame
        tf.margin_left=tf.margin_right=0
        tf.margin_top=tf.margin_bottom=0
        for p in tf.paragraphs:
            p.space_after=Pt(0)
            p.line_spacing=Pt(14)
    text(s,.7,8.04,14.6,.4,a[2],10.5,MUTED,min_size=10)
    s=base(14)
    table(s,content[13]['table'],.7,2.4,[5.25,3.53,3.55,2.26],.57,15)
    for i in range(1,len(content[13]['table'])):
        rect(s,13.03,2.4+i*.57,2.235,.545,'E8F5EE')
        text(s,13.15,2.49+i*.57,2,.4,'✓ 通过',17,DEEP_GREEN,True,PP_ALIGN.CENTER)
    rect(s,.7,7.4,14.57,.8,NAVY)
    text(s,.92,7.5,14.1,.62,content[13]['items'][0],18,WHITE,True)
    s=base(15,True);dark_art(s)
    text(s,1,3,14,1.15,content[14]['title'],52,WHITE,True,PP_ALIGN.CENTER)
    rect(s,7.5,4.55,1,.05,GOLD)
    text(s,1,5.1,14,.7,content[14]['subtitle'],27,'BCD4E1',align=PP_ALIGN.CENTER)


def validate_copy():
    # All original bullets must survive layout, including table values.
    for i,d in enumerate(content):
        shown=''.join(sh.text for sh in prs.slides[i].shapes if sh.has_text_frame)
        normalized=re.sub(r'\s','',shown)
        expected=[d['title'],d['subtitle']]+d['items']
        # Page 12 bar chart replaces its redundant column headings.
        expected += [c for row in d['table'][1:] for c in row]
        for value in expected:
            if re.sub(r'\s','',value) not in normalized:
                raise AssertionError('Missing copy p%d: %r' % (i+1, value))
        bad = re.search(r'H64|TC\d{3}|\bD[0-3]\b|2\s*GHz|0\.5\s*ns|汇报单位|评审对象|汇报对象', shown)
        if bad:
            raise AssertionError('Forbidden token p%d: %r' % (i+1, bad.group(0)))


def main():
    global prs, content, font_file, metric3_path
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--content',type=Path,default=Path('/mnt/data2/cgc/fileserver/ppt_gemini_final_content.md'))
    ap.add_argument('--output-dir',type=Path,default=Path('/mnt/data2/cgc/fileserver'))
    ap.add_argument('--font-file',type=Path)
    ap.add_argument('--render',action='store_true')
    args=ap.parse_args()
    font_file=args.font_file
    if not font_file:
        found=subprocess.check_output(['fc-match','-f','%{file}',FONT],text=True)
        font_file=Path(found)
        family=subprocess.check_output(['fc-match','-f','%{family}',FONT],text=True)
        assert FONT.lower() in family.lower(), f'Microsoft YaHei required, got {family}'
    content=parse(args.content)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    make_metric_figure(args.output_dir, 1)
    make_metric_figure(args.output_dir, 2)
    make_metric_figure(args.output_dir, 4)
    metric3_path=args.output_dir/'ubcc-metric3-matrix-reductions.png'
    prs=Presentation(); prs.slide_width=Inches(PAGE_W); prs.slide_height=Inches(PAGE_H)
    prs.core_properties.title='UBCC 跨节点缓存一致性系统阶段验收汇报'
    prs.core_properties.created=datetime(2026,10,12,9,0,0)
    prs.core_properties.modified=datetime(2026,10,12,9,0,0)
    build(); validate_copy()
    assert len(prs.slides)==15
    for s in prs.slides:
        for sh in s.shapes:
            assert sh.left >= 0 and sh.top >= 0
            assert sh.left+sh.width <= prs.slide_width+10
            assert sh.top+sh.height <= prs.slide_height+10
    out=args.output_dir; out.mkdir(parents=True,exist_ok=True)
    target=out/'UBCC阶段验收汇报.pptx'; prs.save(target)
    with zipfile.ZipFile(target) as archive:
        media = [name for name in archive.namelist() if name.startswith('ppt/media/')]
        assert media, 'PPT must contain embedded figures'
    review=out/'UBCC阶段验收汇报_review'; review.mkdir(exist_ok=True)
    if args.render:
        for pattern in ('page-*.png', 'contact-*.png'):
            for stale in review.glob(pattern):
                stale.unlink()
        target.with_suffix('.pdf').unlink(missing_ok=True)
        subprocess.run(['soffice','-env:UserInstallation=file:///mnt/data2/cgc/tmp/ubcc-acceptance-profile',
                        '--headless','--convert-to','pdf','--outdir',str(out),str(target)],check=True)
        import fitz
        doc=fitz.open(target.with_suffix('.pdf')); assert len(doc)==len(content)
        for i,page in enumerate(doc):
            page.get_pixmap(matrix=fitz.Matrix(1.5,1.5)).save(review/f'page-{i+1:02d}.png')
            for block in page.get_text('dict')['blocks']:
                if block['type']==0:
                    x0,y0,x1,y1=block['bbox']
                    assert x0 >= 0 and y0 >= 0 and x1 <= page.rect.width and y1 <= page.rect.height
            # Also verify that every generated text box fits the slide. Detailed
            # glyph-to-box checks are not reliable with LibreOffice's line-height
            # expansion for CJK fonts; measured fit is asserted before export.
        # Contact sheets are navigation aids; full page PNGs are the review source.
        for start in range(0,len(content),8):
            sheet=Image.new('RGB',(1200,1400),'#dce6ed')
            for k in range(8):
                if start + k >= len(content): break
                im=Image.open(review/f'page-{start+k+1:02d}.png').convert('RGB')
                im.thumbnail((584,329)); x=8+(k%2)*600; y=8+(k//2)*350
                sheet.paste(im,(x,y))
                ImageDraw.Draw(sheet).text((x,y+331),f'{start+k+1:02d}',fill='#112c44')
            sheet.save(review/f'contact-{start+1:02d}-{min(start+8,len(content)):02d}.png')
    (review/'manifest.json').write_text(json.dumps({
        'pages':len(content),'titles':titles,'font':FONT,'embedded_media':len(media),'content_sha256':hashlib.sha256(args.content.read_bytes()).hexdigest(),
        'checks':['complete authoritative copy','forbidden terminology','shape bounds','measured text fit',
                  'PDF page bounds'] if args.render else ['copy','shape bounds','measured text fit'],
        'text_boxes':text_checks},ensure_ascii=False,indent=2))
    print(target)
    print('\n'.join(f'{i+1:02d} {t}' for i,t in enumerate(titles)))


if __name__=='__main__':
    main()
