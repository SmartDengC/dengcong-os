"""Owner-controlled local ingestion and database initialization."""
import argparse
import json
from datetime import date
from pathlib import Path

import yaml
from sqlalchemy import text

from app.memory.service import MemoryStore, configured_engine
from app.time_format import format_timestamps


def import_decision(store: MemoryStore, path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('status') != 'confirmed_decision':
        raise ValueError('Only explicitly confirmed decisions may be imported')
    return store.add(kind='decision', title=data['context'],
                     body=f"{data['context']}；备选：{'、'.join(data['options'])}；选择：{data['selected']}",
                     source=data['source'], occurred_on=date.fromisoformat(str(data['date'])),
                     details={k: data.get(k) for k in ('options', 'selected', 'outcome')}, record_id=data['id'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    subs.add_parser('check', help='Check connectivity without creating tables or writing data')
    subs.add_parser('init')
    imp = subs.add_parser('import-decision')
    imp.add_argument('file', type=Path)
    exp = subs.add_parser('record-experience')
    exp.add_argument('--title', required=True)
    exp.add_argument('--body', required=True)
    exp.add_argument('--date', required=True, type=date.fromisoformat)
    query = subs.add_parser('search')
    query.add_argument('query')
    query.add_argument('--kind', choices=['experience', 'decision', 'feedback'])
    args = parser.parse_args()
    store = MemoryStore(configured_engine())
    if args.command == 'check':
        with store.engine.connect() as connection:
            connection.execute(text('SELECT 1')).scalar_one()
        result = {'connected': True, 'dialect': store.engine.dialect.name}
    elif args.command == 'init':
        store.initialize()
        result = {'initialized': True}
    elif args.command == 'import-decision':
        result = import_decision(store, args.file)
    elif args.command == 'record-experience':
        result = store.add(kind='experience', title=args.title, body=args.body, source='owner_cli', occurred_on=args.date)
    else:
        result = store.search(args.query, kind=args.kind)
    print(json.dumps(format_timestamps(result), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
