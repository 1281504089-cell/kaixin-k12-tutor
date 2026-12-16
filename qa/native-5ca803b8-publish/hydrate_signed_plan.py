"""Materialize the frozen JSON inputs exactly, without writing outside the plan."""
from base64 import b64decode
from gzip import decompress
import json
from pathlib import Path
import re

HERE=Path(__file__).resolve().parent
raw=decompress(b64decode(b''.join(f.read_bytes() for f in sorted(HERE.glob('signed-plan-*.b64'))),validate=True))
assert len(raw)<2*1024**2
rows=json.loads(raw)
assert len(rows)==131 and 'deployment-lock.json' in rows
for name,value in rows.items():
    assert name=='deployment-lock.json' or re.fullmatch(r'(?:feed/github|previous)/runtime-[a-zA-Z0-9.-]+\.json',name)
    path=HERE/name
    path.parent.mkdir(exist_ok=True,parents=True)
    data=value.encode('utf-8')
    if path.exists():
        assert path.is_file() and path.read_bytes()==data
    else:
        with path.open('xb') as out:
            out.write(data)
