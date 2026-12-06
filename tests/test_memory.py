from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from app.memory.service import MemoryStore
from app.memory.cli import import_decision


@pytest.fixture
def store(tmp_path):
    engine = create_engine(f'sqlite:///{tmp_path / "memory.db"}')
    store = MemoryStore(engine)
    store.initialize()
    yield store
    engine.dispose()


def test_import_idempotent(store):
    path = Path(__file__).resolve().parents[1] / 'docs/decision-0001.yaml'
    first = import_decision(store, path)
    second = import_decision(store, path)
    assert first['id'] == second['id'] == 'DEC-0001'
    assert first['details']['selected'] == 'Python'
    assert 'candidate_rule' not in first['details']
    assert len(store.search('python', kind='decision')) == 1


def test_persist_and_filter(store):
    store.add(kind='experience', title='Python 学习', body='Agent 开发', source='owner_cli', occurred_on=date.today())
    store.add(kind='feedback', title='Python 建议', body='待核实', source='mcp_client_unverified', occurred_on=date.today())
    other = MemoryStore(store.engine)
    assert len(other.search('Python')) == 2
    assert other.search('Python', kind='feedback')[0]['status'] == 'pending_review'
    assert other.search('Python', kind='decision') == []


def test_literal_search_and_validation(store):
    store.add(kind='experience', title='测试 100%', body='abc', source='owner_cli', occurred_on=date.today())
    assert len(store.search('%')) == 1
    assert store.search('_') == []
    with pytest.raises(ValueError): store.search(' ')
    with pytest.raises(ValueError): store.search('abc', 21)
    with pytest.raises(ValueError): store.add(kind='decision', title='a', body='b', source='c', occurred_on=date.today(), details={'options':['Java'], 'selected':'Python'})


def test_no_overwrite(store):
    fields = dict(kind='experience', title='first', body='body', source='owner_cli', occurred_on=date.today(), record_id='X')
    store.add(**fields)
    with pytest.raises(ValueError): store.add(**(fields | {'title':'other'}))
    assert store.search('first')[0]['title'] == 'first'


def test_cli_check_read_only(tmp_path, monkeypatch, capsys):
    import json
    from sqlalchemy import inspect
    from app.memory.cli import main
    engine = create_engine(f'sqlite:///{tmp_path / "check.db"}')
    monkeypatch.setattr('app.memory.cli.configured_engine', lambda: engine)
    monkeypatch.setattr('sys.argv', ['memory.cli', 'check'])
    main()
    assert json.loads(capsys.readouterr().out) == {'connected': True, 'dialect': 'sqlite'}
    assert inspect(engine).get_table_names() == []
    engine.dispose()
