"""Emit only the certification fields and distributable file identities."""
import json
import os
from pathlib import Path
import re

root = Path('native-evidence')
proof = json.loads((root / 'native-acceptance.json').read_bytes())
readback = json.loads((root / 'media-readback.json').read_bytes())
lock = json.loads(Path(__file__).with_name('input-lock.json').read_bytes())
target = proof['target']
assert target == 'windows-x64' and list(lock['targets']) == [target]
assert proof['passed'] is True and proof['source_commit'] == lock['source_commit']
assert proof['workflow_sha'] == os.environ['GITHUB_SHA'] and proof['run_id'] == os.environ['GITHUB_RUN_ID']
assert proof['core'] == lock['core'] and proof['offline_core'] == lock['offline_core']
assert proof['transition']['passed'] and proof['transition']['oneConfirmation']
assert proof['transition']['currentAfterRecheck'] and proof['transition']['preservedLearningRecord']
assert proof['transition']['textbookReplacementVerified'] and proof['full_fallback']['textbookReplacementVerified']
assert proof['full_fallback']['passed'] and proof['recovery']['learning_record_intact']
assert proof['recovery']['phase'] == 'recovered' and proof['fresh_install']['textbook_originals_verified'] == lock['textbook_count']
assert proof['transition']['textbook_index_ready'] == proof['fresh_install']['textbook_index_ready'] == lock['textbook_count']
for route in ('transition', 'full_fallback'):
    assert proof[route]['textbooksBefore'] == len(lock['previous_textbook_ids'])
    assert proof[route]['textbooksAfter'] == lock['textbook_count']
    assert proof[route]['bnuVolumesVerified'] == len(lock['bnu_textbooks'])
    assert proof[route]['humanitiesPagesVerified'] == len(lock['humanities'])
rows = []
for media in proof['installer_media']:
    name, size, sha = (media[k] for k in ('file', 'bytes', 'sha256'))
    assert re.fullmatch(r'Kaixin-Super-Scholar-[A-Za-z0-9._-]+', name)
    assert 0 < size < 2**31 and re.fullmatch(r'[a-f0-9]{64}', sha)
    matches = [row for row in readback if row['name'] == name]
    row = dict(name=name, bytes=size, sha256=sha)
    if matches:
        remote, = matches
        assert remote['size'] == size and remote['sha256'] == sha and isinstance(remote['id'], int)
        row['id'] = remote['id']
    else:
        assert target == 'windows-x64' and re.search(r'-Runtime\.00[1-4]$', name)
    rows.append(row)
print('KX_NATIVE_RESULT ' + json.dumps(dict(target=target, workflow_sha=proof['workflow_sha'],
      run_id=int(proof['run_id']), attempt=int(os.environ['GITHUB_RUN_ATTEMPT']),
      source_commit=lock['source_commit'], online_sha256=lock['core']['sha256'],
      offline_sha256=lock['offline_core']['sha256'], passed=True, textbooks=lock['textbook_count'],
      humanities_pages=len(lock['humanities']), media=rows), separators=(',', ':')))
