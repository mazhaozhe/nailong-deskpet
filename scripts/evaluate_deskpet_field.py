"""Replay the external synthetic field pack, keeping raw outputs separate from labels."""
import argparse
import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import patch


def cases(root):
    for pattern, prefix, total in [('08-*/通知拆解标准答案.md', 'N', 50), ('29-*.md', 'D', 43),
                                   ('30-*.md', 'N', 55), ('33-*.md', '', 30)]:
        count = 0
        for row in next(root.glob(pattern)).read_text('utf-8-sig').splitlines():
            if not re.match(r'^\|\s*' + prefix + r'\d', row):
                continue
            name, text, target = (s.strip() for s in row.split('|')[1:4])
            key = name.split()[0]
            yield key, re.sub(r' *↵ *', '\n', text), target
            count += 1
        assert count == total, (pattern, count)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--reports', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--offline', action='store_true', required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    root = args.reports
    hashes = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in root.rglob('*') if p.is_file() and not p.name.startswith('~$')}
    (args.out/'sha256.json').write_text(json.dumps(hashes, ensure_ascii=False, indent=2), 'utf8')
    os.environ.pop('DEEPSEEK_API_KEY', None)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['DESKPET_DATA_DIR'] = tmp
        from fastapi.testclient import TestClient
        from apps.deskpet.backend.app import create_app
        from apps.deskpet.backend import clock, notice_document_service as service
        from scripts.benchmark_notice import parse_file
        original = service._finish_notice
        blocks = []

        async def capture(entries, *a, **kw):
            blocks.extend((b.source, b.text) for b in entries)
            return await original(entries, *a, **kw)

        with (patch.object(clock, 'real_now', return_value=datetime.fromisoformat('2026-12-11T12:00:00+08:00')),
              patch.object(service, '_finish_notice', capture),
              TestClient(create_app(), headers={'X-User-Id': str(uuid.uuid4())}) as client,
              (args.out/'results.jsonl').open('x', encoding='utf8') as f):
            client.post('/api/settings/model-switch', json={'state': 'off'}).raise_for_status()
            for key, text, expected in cases(root):
                blocks.clear()
                if key == '25':
                    assert not client.get('/api/todos').json()['data']
                    for title, deadline in [('青纸回执', '14T16:00'), ('白纸展板', '16T18:30')]:
                        client.post('/api/todos', json={'title': title, 'deadline': '2026-12-'+deadline+':00+08:00'}).raise_for_status()
                start = time.perf_counter()
                if key.isdecimal():
                    result = client.post('/api/chat', json={'message': text, 'session_id': 'field'}).raise_for_status().json()
                elif len(key) == 3 and key >= 'N39':
                    files = [p for p in root.glob(f'08-*/**/{key}*') if '图片' not in p.name
                             and (key != 'N50' or '页角' in p.name)]
                    path, = files
                    result = parse_file(client, path.name, path.read_bytes())[-1]
                else:
                    result = client.post('/api/notice/parse', json={'notice_text': text}).raise_for_status().json()
                elapsed = (time.perf_counter()-start)*1000
                print(json.dumps(dict(key=key, expected=expected, blocks=blocks, result=result, ms=elapsed),
                                 ensure_ascii=False), file=f, flush=True)


if __name__ == '__main__':
    main()
