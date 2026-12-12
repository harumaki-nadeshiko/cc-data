"""Update native Word tables of contents and export PDF with container LibreOffice."""
import time
from pathlib import Path
import uno
from com.sun.star.beans import PropertyValue

def prop(name,value):
    p=PropertyValue();p.Name=name;p.Value=value;return p

local=uno.getComponentContext()
resolver=local.ServiceManager.createInstanceWithContext('com.sun.star.bridge.UnoUrlResolver',local)
for _ in range(60):
    try:
        ctx=resolver.resolve('uno:socket,host=localhost,port=2002;urp;StarOffice.ComponentContext');break
    except Exception:time.sleep(1)
desktop=ctx.ServiceManager.createInstanceWithContext('com.sun.star.frame.Desktop',ctx)
for n in range(1,4):
    version=__import__('os').environ.get('DELIVERABLE_VERSION','v3_3')
    path=Path(__import__('os').environ.get('DELIVERABLE_OUT','/out'))/f'deliverable{n}_{version}.docx'
    doc=desktop.loadComponentFromURL(uno.systemPathToFileUrl(str(path)),'_blank',0,(prop('Hidden',True),prop('UpdateDocMode',3)))
    indexes=doc.getDocumentIndexes();assert indexes.Count==1
    for _ in range(3):indexes.getByIndex(0).update();doc.refresh()
    doc.store()
    doc.storeToURL(uno.systemPathToFileUrl(str(path.with_suffix('.pdf'))),(prop('FilterName','writer_pdf_Export'),prop('Overwrite',True)))
    doc.close(True)
    print(path)
desktop.terminate()
