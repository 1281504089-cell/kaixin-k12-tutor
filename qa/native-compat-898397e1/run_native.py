"""Use the published native installer shell and the pinned private candidate bytes."""

from contextlib import closing, contextmanager
from functools import partial
from hashlib import file_digest, sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sqlite3
import tempfile
import threading
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
RECIPE = HERE

from ci_fresh_install import MACHINES, verify_signature
from ci_repackage import install_native, prepare_candidate, read, replace_included_core, run, write
from draft_assets import draft, historical_installers, pinned_draft_asset

LOCK = read(HERE / 'input-lock.json')
MEMORY = Path('data/user/memory/L3/profile.md')
MARKER = '898397e1 桌面原生验收的合成学习记录\n'.encode()


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def stop(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'],
                       check=False, capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    process.wait(timeout=40)


def boot(executable, home, log, **extra):
    env = {**os.environ, 'OPEN_DEEPTUTOR_TEST_HOME': str(home), **extra}
    for credential in ('GH_TOKEN','GITHUB_TOKEN'):
        env.pop(credential,None)
    with log.open('ab') as out:
        return subprocess.Popen([str(executable)], cwd=executable.parent, env=env,
                                stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=os.name != 'nt')


def poll(function, seconds, label):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := function():
            return result
        time.sleep(1)
    raise TimeoutError(label)


def wait_ready(process, home, wanted, log_offset=0):
    def verified():
        assert process.poll() is None, 'Native app exited before learning UI was ready'
        runtime_log = home / 'logs/runtime.log'
        if not runtime_log.exists():
            return
        with runtime_log.open('rb') as stream:
            stream.seek(log_offset)
            text = stream.read().decode('utf-8', 'replace')
        if 'Desktop startup failed:' in text:
            raise RuntimeError(text[-1800:])
        urls = re.findall(r'Local:\s+(http://127\.0\.0\.1:\d+)', text)
        if not urls or not (home / 'active.json').exists() or read(home / 'active.json') != wanted:
            return
        try:
            root = urls[-1]
            with urlopen(root + '/api/settings/ui', timeout=4) as response:
                assert response.status == 200 and json.load(response)['language'] == 'zh'
            with urlopen(root + '/chat', timeout=6) as response:
                if response.status == 200:
                    return {'active_commit': wanted['commit'], 'native_pid': process.pid,
                            'chat': True, 'backend_through_ui': True, 'origin':root}
        except OSError:
            return
    return poll(verified, 900, 'Native learning UI never became ready')


class LocalFeed(BaseHTTPRequestHandler):
    def __init__(self, *args, files, **kwargs):
        self.files = files
        super().__init__(*args, **kwargs)
    def do_GET(self):
        file = self.files.get(self.path.removeprefix('/'))
        if file is None:
            self.send_error(404)
            return
        size = file.stat().st_size
        etag = '"' + self.server.asset_hashes[file] + '"'
        start = 0
        requested = self.headers.get('Range')
        if requested:
            bound = re.fullmatch(r'bytes=(\d+)-', requested)
            if not bound or not 0 < int(bound[1]) < size or self.headers.get('If-Match') != etag:
                self.send_error(416)
                return
            start = int(bound[1])
        self.send_response(206 if start else 200)
        self.send_header('Content-Length', str(size-start))
        self.send_header('ETag', etag)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json' if file.suffix == '.json' else 'application/gzip')
        if start:
            self.send_header('Content-Range', f'bytes {start}-{size-1}/{size}')
        self.end_headers()
        with file.open('rb') as stream:
            stream.seek(start)
            shutil.copyfileobj(stream, self.wfile, 1024*1024)


@contextmanager
def loopback(files):
    with ThreadingHTTPServer(('127.0.0.1', 0), partial(LocalFeed, files=files)) as feed:
        feed.asset_hashes = {file: sha(file) for file in files.values()}
        worker = threading.Thread(target=feed.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{feed.server_port}'
        finally:
            feed.shutdown()
            worker.join()


def reseal_mac(resources):
    if os.name != 'nt':
        app = resources.parent.parent
        for attempt in range(2):
            try:
                run('/usr/bin/codesign','--force','--sign','-',app,timeout=1500,capture_output=True)
                run('/usr/bin/codesign','--verify','--deep','--strict',app,timeout=1500,capture_output=True)
                return
            except subprocess.CalledProcessError:
                if attempt: raise
                time.sleep(5)


def recover(executable, home, baseline, output):
    journal = home / 'upgrade.json'
    transaction = read(journal)
    assert transaction['phase'] == 'complete' and transaction['previous'] == baseline
    backup = Path(transaction['backup']).resolve(strict=True)
    assert backup.parent == (home / 'backups').resolve()
    assert (backup / MEMORY).read_bytes() == MARKER
    # Reopen the updated native launcher with a deliberately interrupted local transaction.
    (home / 'workspace' / MEMORY).write_bytes(b'Uncommitted synthetic interruption\n')
    write(journal, {**transaction,'phase':'testing'})
    start = (home/'logs/runtime.log').stat().st_size
    process = boot(executable, home, output/'recovery.log')
    try:
        ready = wait_ready(process, home, baseline, start)
        assert read(journal)['phase'] == 'recovered'
        route = home/'workspace-location.json'
        restored = home/read(route)['name'] if route.exists() else home/'workspace'
        assert (restored/MEMORY).read_bytes() == MARKER
        return {**ready,'phase':'recovered','learning_record_intact':True}
    finally:
        stop(process)


def verify_installed_math(origin, profile, core):
    seed=core/'deeptutor/services/student_learning/math-material-defaults'
    seed_manifest=read(seed/'.kaixin-math-materials.json')
    records=seed_manifest['originals']
    assert len(records)==3
    assert set(path.name for path in (seed/'raw').iterdir())=={value['sha256']+'.pdf' for value in records.values()}
    endpoint=origin+'/api/knowledge-bases'
    setup=origin+'/api/settings/workspace/student-study'
    with urlopen(Request(setup,method='POST'),timeout=65) as response:
        project,=(row for row in json.load(response) if row['subject']=='math')
    scope='?dt_workspace='+quote(project['workspace_id'],safe='')+'&resource_library=true'
    with urlopen(endpoint+'/list'+scope,timeout=50) as response:
        listed,=(row for row in json.load(response) if row.get('name')=='初中数学长期资料')
    assert listed['read_only'] is True and listed['id'], {'id':listed['id'],'read_only':listed['read_only']}
    files_path=endpoint+'/'+quote(listed['id'],safe='')+'/files'
    with urlopen(files_path+scope,timeout=20) as response:
        shown={row['name']:row['size'] for row in json.load(response)['files'] if row['type']=='file'}
    assert shown=={key:entry['bytes'] for key,entry in records.items()}
    for key,entry in records.items():
        page=files_path+'/'+quote(key,safe='')+scope+'&source_hash='+entry['sha256']
        with urlopen(Request(page,headers={'Range':'bytes=0-4'}),timeout=65) as response:
            assert response.status in (200,206) and response.read(5)==b'%PDF-'
    manifest,=(p for p in (profile/'workspace').rglob('.kaixin-math-materials.json') if p.parent.name=='初中数学长期资料')
    assert read(manifest)==seed_manifest
    index=manifest.with_name('page_ocr.sqlite3')
    assert sha(index)==seed_manifest['index_sha256']
    with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as database:
        counts=dict(database.execute('SELECT source_key, COUNT(DISTINCT page) FROM pages GROUP BY source_key'))
        for source_key, row in records.items():
            hits=database.execute("SELECT COUNT(*) FROM pages WHERE source_key=? AND digest=? AND text LIKE ?",
                                  (source_key,row['sha256'],'%二次函数%')).fetchone()[0]
            assert hits>0, source_key
    assert counts=={key:value['indexed_pages'] for key,value in records.items()} and sum(counts.values())==674
    return {'originals_present':len(shown),'original_pages':sum(counts.values()),'original_titles_and_bytes_verified':True,'scoped_math_project_read_only':True,'indexed_body_text_verified':True}


def verify_textbook_index(profile, expected):
    location = profile / 'workspace-location.json'
    workspace = profile / (read(location)['name'] if location.exists() else 'workspace')
    catalog, = workspace.rglob('student-textbooks/catalog.json')
    ids = {book['id'] for book in read(catalog)['books']}
    assert ids == set(expected), 'Installed textbook catalogue differs from the frozen set'
    database = catalog.parent.parent / 'reading/_catalog.sqlite3'
    assert database.is_file() and not database.is_symlink()
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        ready = {row[0] for row in conn.execute("SELECT material_id FROM reading_materials WHERE status='ready'")}
    assert ids <= ready, 'The installed reading index is missing ready textbook originals'
    return len(ids)

