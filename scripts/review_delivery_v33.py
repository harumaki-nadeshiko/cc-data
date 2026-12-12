"""Scan every delivery PDF page and render contact sheets in Docker."""
from pathlib import Path
import json
import subprocess
import xml.etree.ElementTree as ET
from PIL import Image,ImageDraw

out=Path('/review');out.mkdir(exist_ok=True)
report=[]
for d in (1,2,3):
    pdf=Path('/out')/f'deliverable{d}_v3_3.pdf'
    subprocess.run(['pdftotext','-bbox',str(pdf),str(out/f'd{d}.html')],check=True)
    subprocess.run(['pdftoppm','-scale-to','1000','-png',str(pdf),str(out/f'd{d}')],check=True)
    pages=ET.parse(out/f'd{d}.html').getroot().findall('.//{*}page')
    thumbs=[]
    for i,page in enumerate(pages,1):
        words=page.findall('.//{*}word');text=' '.join(w.text or '' for w in words)
        outside=[w.text for w in words if float(w.get('xMin'))<20 or float(w.get('xMax'))>float(page.get('width'))-20]
        report.append(dict(document=d,page=i,chars=len(text),outside=outside,text=text))
        im=Image.open(out/f'd{d}-{i:02d}.png').convert('RGB');im.thumbnail((354,500))
        tile=Image.new('RGB',(374,530),'white');tile.paste(im,(10,25));ImageDraw.Draw(tile).text((10,5),f'D{d} page {i}',fill='black');thumbs.append(tile)
    for start in range(0,len(thumbs),9):
        sheet=Image.new('RGB',(1122,1590),'#ccc')
        for k,im in enumerate(thumbs[start:start+9]):sheet.paste(im,(k%3*374,k//3*530))
        sheet.save(out/f'd{d}-sheet-{start//9+1}.png')
    print('D',d,'pages',len(pages))
(out/'scan.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print('outside',[(r['document'],r['page'],r['outside']) for r in report if r['outside']])
