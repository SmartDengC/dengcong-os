import pytest
from app.cognition.service import load_skill, search_sections

@pytest.fixture
def skill(tmp_path):
    p = tmp_path / 'SKILL.md'
    p.write_text('---\nname: example\ndescription: example skill\n---\n# 示例\n## 身份卡\n开发者\n## 决策启发式\n优先复用工具\n## 知识索引\n检索笔记\n', encoding='utf-8')
    return p

def test_load(skill):
    s = load_skill(skill)
    assert s.metadata.name == 'example'
    assert len(s.content_sha256) == 64
    assert all(x.status == 'legacy_unreviewed' for x in s.sections)

def test_search(skill):
    s = load_skill(skill)
    assert search_sections(s, '工具')[0].heading == '决策启发式'
    assert search_sections(s, '不存在') == []
    with pytest.raises(ValueError): search_sections(s, '')
    with pytest.raises(ValueError): search_sections(s, '工具', 21)

def test_invalid(tmp_path):
    p = tmp_path / 'SKILL.md'; p.write_text('no metadata')
    with pytest.raises(ValueError): load_skill(p)

def test_revision(skill):
    a = load_skill(skill)
    skill.write_text(skill.read_text()+'\n追加内容', encoding='utf-8')
    assert a.content_sha256 != load_skill(skill).content_sha256
