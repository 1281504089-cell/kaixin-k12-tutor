"""Ship only the five additional assets and the ordering of the locked offline core."""
import argparse
from contextlib import contextmanager
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile
import tempfile
import zlib

MATH='core/deeptutor/services/student_learning/math-material-defaults/'
ATTRS=('mode','uid','gid','size','mtime','linkname','uname','gname','devmajor','devminor','pax_headers')
BUF=1024**2


def sha(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def verify(file, record):
    assert file.stat().st_size==record['bytes'] and sha(file)==record['sha256'], file.name


@contextmanager
def writer(destination):
    with destination.open('xb') as sink, gzip.GzipFile(filename='',mode='wb',fileobj=sink,mtime=0,compresslevel=4) as zipped, \
         tarfile.open(fileobj=zipped,mode='w|',format=tarfile.PAX_FORMAT) as archive:
        yield archive


def prepare(offline, thin_index, layer, lock):
    verify(offline,lock['offline_core'])
    target={item['file']:item for item in json.loads(thin_index.read_bytes())['files']}
    rows=[]
    with tarfile.open(offline,mode='r|gz') as original, writer(layer) as bundle:
        missing=set(target)
        extras=0
        for entry in original:
            name=entry.name
            assert entry.isfile(),name
            metadata={key:getattr(entry,key) for key in ATTRS}
            if name.startswith(MATH):
                content=original.extractfile(entry)
                staged=io.BytesIO()
                while block:=content.read(BUF):
                    staged.write(block)
                checksum=hashlib.sha256(staged.getbuffer()).hexdigest()
                assert entry.size==staged.tell()
                staged.seek(0)
                bundle.addfile(entry,staged)
                extras+=1
            else:
                missing.remove(name)
                row=target[name]
                checksum=row['sha256']
                assert (entry.size,entry.mode)==(row['bytes'],row['mode']),name
            rows.append({'name':name,'metadata':metadata,'sha256':checksum})
        assert not missing and extras==5
        recipe=json.dumps({'compression':zlib.ZLIB_RUNTIME_VERSION,'rows':rows},separators=(',',':')).encode()
        info=tarfile.TarInfo('offline-recipe.json')
        info.size=len(recipe)
        bundle.addfile(info,io.BytesIO(recipe))
    print(json.dumps({'name':layer.name,'bytes':layer.stat().st_size,'sha256':sha(layer),'extra_assets':extras}),flush=True)


def rebuild(baseline, delta, layer, destination, lock):
    assert sha(baseline)==lock['targets']['macos-x64']['delta']['fromCoreSha256']
    descriptor=lock['targets']['macos-x64']['delta']
    verify(delta,descriptor)
    assert not destination.exists()
    with tarfile.open(layer,mode='r:gz') as first:
        meta=first.getmember('offline-recipe.json')
        assert meta.size<16*1024**2
        order=json.load(first.extractfile(meta))['rows']
    wanted={row['name']:row for row in order}
    assert len(wanted)==len(order)==12199
    partial=destination.with_name(destination.name+'.partial')
    try:
        with tempfile.TemporaryDirectory(prefix='verified-core-input-',dir=destination.parent) as folder:
            folder=Path(folder)
            remaining=set(wanted)
            for source in (layer,delta,baseline):
                with tarfile.open(source,mode='r|gz') as container:
                    for item in container:
                        name=item.name
                        if name not in remaining:
                            continue
                        row=wanted[name]
                        checksum=row['sha256']
                        assert re.fullmatch('[0-9a-f]{64}',checksum) and item.isfile() and item.size==row['metadata']['size'],name
                        cached=folder/checksum
                        if not cached.is_file():
                            digest=hashlib.sha256()
                            with cached.open('xb') as output, container.extractfile(item) as body:
                                while block:=body.read(BUF):
                                    output.write(block)
                                    digest.update(block)
                            assert digest.hexdigest()==checksum,name
                        remaining.remove(name)
            assert not remaining, sorted(remaining)[:5]
            with writer(partial) as output:
                for row in order:
                    entry=tarfile.TarInfo(row['name'])
                    for key,value in row['metadata'].items():
                        setattr(entry,key,value)
                    with (folder/row['sha256']).open('rb') as body:
                        output.addfile(entry,body)
            verify(partial,lock['offline_core'])
            partial.rename(destination)
    finally:
        partial.unlink(missing_ok=True)
    print(json.dumps({'reproduced_exact_archived_bytes':True,'name':destination.name,'compression':zlib.ZLIB_RUNTIME_VERSION}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--lock',type=Path,required=True)
    subs=p.add_subparsers(dest='command',required=True)
    setup=subs.add_parser('prepare')
    for value in ('offline','thin-index','layer'):
        setup.add_argument(value.replace('-','_'),type=Path)
    pack=subs.add_parser('rebuild')
    for value in ('baseline','delta','layer','destination'):
        pack.add_argument(value,type=Path)
    a=p.parse_args()
    lock=json.loads(a.lock.read_bytes())
    if a.command=='prepare':
        prepare(a.offline,a.thin_index,a.layer,lock)
    else:
        rebuild(a.baseline,a.delta,a.layer,a.destination,lock)
