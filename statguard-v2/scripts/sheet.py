"""Read plain OOXML cell values without relying on optional spreadsheet engines."""
import re,zipfile,posixpath
from xml.etree import ElementTree as ET

def matrix(path,sheet):
    with zipfile.ZipFile(path) as z:
        if sum(v.file_size for v in z.infolist())>100_000_000:raise ValueError('Workbook exceeds local unpack limit')
        def xml(name):return ET.fromstring(z.read(name))
        rel={r.get('Id'):r.get('Target') for r in xml('xl/_rels/workbook.xml.rels')}
        names={r.get('name'):rel[next(v for k,v in r.attrib.items() if k.endswith('}id'))] for r in xml('xl/workbook.xml').findall('.//{*}sheet')}
        sheet=sheet or next(iter(names))
        name=posixpath.normpath(posixpath.join('xl',names[sheet])).lstrip('/')
        root=xml(name)
        strings=[]
        def text(v):return ''.join(n.text or '' for n in v.findall('.//{*}t'))
        if 'xl/sharedStrings.xml' in z.namelist():strings=[text(s) for s in xml('xl/sharedStrings.xml')]
        if root.find('.//{*}mergeCell') is not None:raise ValueError('Review merged ranges before export')
        values={}
        for c in root.findall('.//{*}c'):
            if c.find('{*}f') is not None or c.get('t')=='e':raise ValueError('Export verified values, formula or error at '+c.get('r'))
            letters,row=re.fullmatch(r'([A-Z]+)(\d+)',c.get('r')).groups()
            col=0
            for ch in letters:col=26*col+ord(ch)-64
            v=c.findtext('{*}v','')
            if c.get('t')=='s':v=strings[int(v)]
            elif c.get('t')=='inlineStr':v=text(c)
            if v:values[int(row),col]=v
        rows=max(i for i,j in values)
        cols=max(j for i,j in values)
        if rows*cols>2_000_000:raise ValueError('Export a dense rectangular range')
        return [[values.get((i,j),'') for j in range(1,cols+1)] for i in range(1,rows+1)],dict(sheet=sheet,sheets=list(names),warning='Raw stored values only, confirm dates, formats and hidden rows')
