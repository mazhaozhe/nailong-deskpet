"""Run the same isolated worker in a clean archived checkout and the candidate."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter, process_time
import uuid


def prepare(folder):
    from scripts.benchmark_notice import mixed_pdf, word_table, long_paste
    from pypdf import PdfReader, PdfWriter
    from scripts.benchmark_notice import native_pdf_page
    folder.mkdir()
    pdf = mixed_pdf()
    word = word_table()
    text = long_paste().encode()
    for i in range(5):
        writer = PdfWriter()
        for j,page in enumerate(PdfReader(io.BytesIO(pdf)).pages):
            if j == 0:
                native_pdf_page(writer, f"Please submit batch {i} receipt")
            else:
                writer.add_page(page)
        writer.write(folder/f"doc{i}.pdf")
    (folder/'table.docx').write_bytes(word)
    (folder/'paste.txt').write_bytes(text)
    (folder/'hashes.json').write_text(json.dumps({p.name:sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}))


def worker(folder):
    sys.path.insert(0, str(Path.cwd()))
    from scripts.benchmark_notice import parse_file
    from scripts.benchmark_deskpet_paths import replay_chat, replay_notice
    from apps.deskpet.backend.app import create_app
    from fastapi.testclient import TestClient
    import contextlib
    import re
    values = {}
    files = {p.name:p.read_bytes() for p in folder.iterdir()}
    for name, digest in json.loads(files['hashes.json']).items():
        assert sha256(files[name]).hexdigest() == digest
    def measure(key, function):
        t, cpu = perf_counter(), process_time()
        result = function()
        values[key] = (perf_counter()-t)*1000
        values[key+'_cpu'] = (process_time()-cpu)*1000
        return result
    for fn, n, label in ((replay_chat,5000,'chat'), (replay_notice,300,'ground')):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            fn(n)
        values[label] = float(re.search(r'median ([\d.]+)',output.getvalue())[1])
    with TestClient(create_app(),headers={'X-User-Id':str(uuid.uuid4())}) as client:
        client.post('/api/settings/model-switch',json={'state':'off'}).raise_for_status()
        def pdf(i):
            return parse_file(client,'file.pdf',files[f'doc{i}.pdf'])
        def verify(events,i):
            assert events[-2]['processed']==121
            items = events[-1]['data']['items']
            assert any('addendum B' in item['text'] and '121' in item['source'] for item in items)
            assert any('archive A' in item['text'] and len(item['sources'])==12 for item in items)
            assert [item['text'] for item in items if 'batch' in item['text']] == [f'Please submit batch {i} receipt']
        for label,i in [('pdf_first',0),('pdf_new',1),('pdf_repeat',1)]:
            verify(measure(label,lambda:pdf(i)),i)
        for i in range(3):
            events = measure('word'+str(i),lambda:parse_file(client,'file.docx',files['table.docx']))
            items = events[-1]['data']['items']
            assert len(items)==300 and all(item['deadline_hint']==f'2027-01-{j%28+1:02d}T18:30:00+08:00' for j,item in enumerate(items))
            text = files['paste.txt'].decode()
            result = measure('paste'+str(i),lambda:client.post('/api/notice/parse',json={'notice_text':text}).raise_for_status().json())
            items = result['data']['items']
            assert len(items)==1200 and all(x['deadline_hint']=='2027-01-08T20:00:00+08:00' for x in items)
        with ThreadPoolExecutor(5) as pool:
            for label,ids in [('parallel_same',[1]*4),('parallel_new',[1,2,3,4])]:
                def parallel():
                    jobs = [pool.submit(pdf,i) for i in ids]
                    response = measure(label+'_query',lambda:pool.submit(client.get,'/api/todos').result())
                    assert response.json()['data']==[]
                    return [job.result() for job in jobs]
                for result,i in zip(measure(label,parallel),ids):
                    verify(result,i)
        assert client.get('/api/todos').json()['data']==[]
    if os.name == 'nt':
        import ctypes
        info = (ctypes.c_size_t*12)()
        ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1),ctypes.byref(info),ctypes.sizeof(info))
        values['peak_mb'] = info[1]/1048576
    print('PAIR',json.dumps(values))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--base',type=Path)
    parser.add_argument('--candidate',type=Path,default=Path.cwd())
    parser.add_argument('--pairs',type=int,default=20)
    args=parser.parse_args()
    folder=args.folder.resolve()
    os.environ.pop('DEEPSEEK_API_KEY',None)
    if not args.base:
        worker(folder)
        return
    if not folder.exists():
        prepare(folder)
    for i in range(args.pairs):
        versions=[('before',args.base),('after',args.candidate)]
        for label,cwd in versions[::1 if i%2==0 else -1]:
            with tempfile.TemporaryDirectory() as temp:
                env={**os.environ,'DESKPET_DATA_DIR':temp,'PYTHONPATH':str(cwd.resolve())}
                proc=subprocess.run([sys.executable,str(Path(__file__).resolve()),str(folder)],cwd=cwd,
                                    env=env,text=True,capture_output=True,timeout=210)
            if proc.returncode:
                print(proc.stderr[-1200:],flush=True)
                raise SystemExit(proc.returncode)
            print(json.dumps(dict(pair=i,version=label,**json.loads(proc.stdout.split('PAIR ')[-1]))),flush=True)


if __name__=='__main__':
    main()
