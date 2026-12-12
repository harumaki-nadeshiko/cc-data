"""Copy v3_3 matrix with equivalent cycle thresholds, preserving ZIP members."""
from pathlib import Path
import zipfile

root = Path('/out')
changes = {'25 ns': '50 cycle', '119.209ns': '238.418 cycle', '500ns': '1000 cycle'}
with zipfile.ZipFile(root / 'UBCC_testcase_matrix_v3_3.xlsx') as src:
    with zipfile.ZipFile(root / 'UBCC_testcase_matrix_v3_4.xlsx', 'w') as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename.endswith('.xml'):
                content = data.decode('utf-8')
                for old, new in changes.items():
                    content = content.replace(old, new)
                data = content.encode('utf-8')
            dst.writestr(info, data)
