"""Reproduce the signed update archive from the offline installer core."""
import argparse
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import tarfile
import zlib

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('offline', type=Path)
p.add_argument('output', type=Path)
p.add_argument('lock', type=Path)
a=p.parse_args()
lock=json.loads(a.lock.read_bytes())
full=lock['offline_core']
thin=lock['core']
def sha(file):
    with file.open('rb') as stream:
        return file_digest(stream,'sha256').hexdigest()

assert (a.offline.stat().st_size,sha(a.offline))==(full['bytes'],full['sha256'])
assert not a.output.exists()
partial=a.output.with_name(a.output.name+'.partial')
excluded=[]
try:
    with a.offline.open('rb') as source, gzip.GzipFile(fileobj=source) as unpacked, tarfile.open(fileobj=unpacked,mode='r|') as incoming, \
        partial.open('xb') as sink, gzip.GzipFile(filename='',mode='wb',fileobj=sink,mtime=0,compresslevel=4) as compressed, \
        tarfile.open(fileobj=compressed,mode='w|',format=tarfile.PAX_FORMAT) as packed:
        for entry in incoming:
            assert entry.isfile(),entry.name
            if entry.name.startswith('core/deeptutor/services/student_learning/math-material-defaults/'):
                excluded.append(entry.name)
                continue
            packed.addfile(entry,incoming.extractfile(entry))
        while unpacked.read(1024**2):
            pass
    result={'compression':zlib.ZLIB_RUNTIME_VERSION,'excluded':len(excluded),'bytes':partial.stat().st_size,'sha256':sha(partial)}
    print(json.dumps(result),flush=True)
    assert result['excluded']==5 and (result['bytes'],result['sha256'])==(thin['bytes'],thin['sha256'])
    partial.rename(a.output)
finally:
    partial.unlink(missing_ok=True)
