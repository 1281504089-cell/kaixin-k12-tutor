"""Repack the unchanged archive except its signed version marker, launcher and shared student-card validator."""
import argparse
from hashlib import file_digest, sha256
import gzip
import io
import json
from pathlib import Path
import re
import tarfile


def sha(file):
    with file.open('rb') as body:
        return file_digest(body,'sha256').hexdigest()


def rewrite(input_path, output_path, plan, payload, kind, inventory=None):
    old=plan['previous'][kind]
    assert (input_path.stat().st_size,sha(input_path))==(old['bytes'],old['sha256'])
    replacements={
        'BUILD_COMMIT':(plan['commit']+'\n').encode(),
        'core/deeptutor/agents/chat/agentic_pipeline.py':(payload/'agentic_pipeline.py').read_bytes(),
        'core/deeptutor/services/student_learning/question_grounding.py':(payload/'question_grounding.py').read_bytes(),
        'core/deeptutor/services/student_learning/study_quiz.py':(payload/'study_quiz.py').read_bytes(),
        'launcher/manifest.json':(payload/'launcher-manifest.json').read_bytes(),
    }
    assert {name:sha256(content).hexdigest() for name,content in replacements.items()}==plan['replacements']
    prefix='core/deeptutor/services/student_learning/math-material-defaults/raw/'
    names={prefix+name:prefix+digest+'.pdf' for name,digest in plan['books'].items()} if kind=='offline' else {}
    assert all(re.fullmatch(r'[0-9a-f]{64}',digest) for digest in plan['books'].values())
    assert not output_path.exists()
    tmp=output_path.with_name(output_path.name+'.partial')
    seen=set()
    changes={}
    try:
        with tarfile.open(input_path,mode='r|gz') as original, tmp.open('xb') as output, \
               gzip.GzipFile(filename='',mode='wb',fileobj=output,mtime=0,compresslevel=4) as packed, \
               tarfile.open(fileobj=packed,mode='w|',format=tarfile.PAX_FORMAT) as new:
            for item in original:
                name=item.name
                assert name not in seen and item.isfile(),name
                seen.add(name)
                if name in names:
                    item.name=names[name]
                    item.pax_headers.pop('path',None)
                assert item.name.isascii(),name
                if name in replacements:
                    body=replacements[name]
                    item.size=len(body)
                    item.pax_headers.pop('size',None)
                    new.addfile(item,io.BytesIO(body))
                    changes[name]={'file':item.name,'bytes':item.size,'mode':item.mode,
                                   'sha256':sha256(body).hexdigest()}
                else:
                    new.addfile(item,original.extractfile(item))
        assert seen.issuperset(replacements) and seen.issuperset(names)
        result={'name':output_path.name,'bytes':tmp.stat().st_size,'sha256':sha(tmp)}
        if kind in plan.get('final',{}):
            assert result==plan['final'][kind]
        tmp.rename(output_path)
    finally:
        tmp.unlink(missing_ok=True)
    if inventory:
        old_index=json.loads(inventory.read_bytes())
        indexed={row['file']:row for row in old_index['files']}
        assert seen==set(indexed)
        indexed.update(changes)
        for old_name,replacement in names.items():
            indexed[replacement]={**indexed.pop(old_name),'file':replacement}
        index={'source_commit':plan['commit'],'files':[indexed[key] for key in sorted(indexed)]}
        (output_path.parent/'core-file-manifest.json').write_text(json.dumps(index,indent=2)+'\n')
    return result


if __name__=='__main__':
    args=argparse.ArgumentParser(description=__doc__)
    for parameter in ('input','output','plan','payload'):
        args.add_argument(parameter,type=Path)
    args.add_argument('kind',choices=('update','offline'))
    args.add_argument('--inventory',type=Path)
    a=args.parse_args()
    p=json.loads(a.plan.read_bytes())
    result=rewrite(a.input,a.output,p,a.payload,a.kind,a.inventory)
    print(json.dumps(result),flush=True)
