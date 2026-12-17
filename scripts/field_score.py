"""Conservative one-to-one field checks. Missing details are failures; not a fluency judge."""
import argparse
import json
from pathlib import Path
import unicodedata
from datetime import datetime


def matches(item, words):
    fields = unicodedata.normalize('NFKC', item['text']+' '+(item.get('time_hint') or ''))
    fields = ''.join(fields.split())
    expected = None
    for word in words:
        if word.startswith('@'):
            expected = word[1:]
        elif word.startswith('#'):
            if len(item.get('sources',[])) < int(word[1:]):
                return False
        elif word.startswith('!'):
            if word[1:] in fields:
                return False
        elif not any(option in fields for option in word.split('~')):
            return False
    deadline = item.get('deadline_hint')
    return (datetime.fromisoformat(deadline).isoformat(timespec='minutes') if deadline else None) == (
        expected+'+08:00' if expected else None)


def correct(items, specification):
    tasks = [part.split() for part in specification.split('/') if part.strip()]
    if len(tasks) != len(items):
        return False
    used = {}
    def assign(i, seen):
        for j, item in enumerate(items):
            if j in seen or not matches(item, tasks[i]):
                continue
            seen.add(j)
            if j not in used or assign(used[j], seen):
                used[j] = i
                return True
        return False
    return all(assign(i,set()) for i in range(len(tasks)))


def independent():
    from apps.deskpet.backend.notice_rules import parse_notice_by_rules
    for i, line in enumerate((Path(__file__).resolve().parents[1]/'tests/fixtures/deskpet_field/independent.txt').read_text('utf8').splitlines(),1):
        text, spec = line.split('|')
        result = parse_notice_by_rules(text).model_dump(mode='json')
        yield {'id':i,'input':text,'spec':spec,'items':result['items'],'pass':correct(result['items'],spec)}


def historical(path):
    labels = json.loads((Path(__file__).resolve().parents[1]/'tests/fixtures/deskpet_field/labels.json').read_text('utf8'))
    for line in path.read_text('utf8').splitlines():
        data=json.loads(line)
        k=data['key']
        if k.isdecimal():
            continue
        spec=labels[k.split('-')[0]]
        items=data['result']['data']['items']
        yield {'id':k,'items':items,'spec':spec,'pass':correct(items,spec)}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--historical',type=Path)
    args=parser.parse_args()
    for row in historical(args.historical) if args.historical else independent():
        print(json.dumps(row,ensure_ascii=False))
