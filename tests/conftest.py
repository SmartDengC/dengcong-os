import pytest


@pytest.fixture
def confirmed_decision_file(tmp_path):
    path = tmp_path / "decision-0001.yaml"
    path.write_text(
        "id: DEC-0001\n"
        "date: 2025-01-02\n"
        "status: confirmed_decision\n"
        "source: test_fixture\n"
        "context: 为测试项目选择编程语言\n"
        "options: [Python, JavaScript]\n"
        "selected: Python\n"
        "outcome: 待观察\n",
        encoding="utf-8",
    )
    return path
