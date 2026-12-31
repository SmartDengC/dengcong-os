"""Statement-building subset of PyMold for workbench list queries."""
from dataclasses import dataclass
from operator import eq, ge, lt
from typing import Any, Literal

from sqlalchemy import Select, inspect, or_


@dataclass(frozen=True)
class QueryCondition:
    field: str
    type: Literal["eq", "ge", "lt"]
    value: Any


@dataclass(frozen=True)
class QueryBody:
    conditions: tuple[QueryCondition, ...] = ()
    keyword: str | None = None
    keyword_fields: tuple[str, ...] = ()
    order_by: tuple[str, ...] = ()


_COMPARISONS = {"eq": eq, "ge": ge, "lt": lt}


def apply_query_body(stmt: Select, model: type, query: QueryBody) -> Select:
    """Compile server-owned query descriptors against mapped attribute names."""
    # Adapted from PyMold 7dc8ca2, backend/pymold/core/query_builder.py and schema.py.
    columns = {column.key: getattr(model, column.key) for column in inspect(model).column_attrs}
    for condition in query.conditions:
        compare = _COMPARISONS[condition.type]
        stmt = stmt.where(compare(columns[condition.field], condition.value))

    if query.keyword and query.keyword_fields:
        # The Workbench searches literal substrings, including SQL wildcard characters.
        stmt = stmt.where(or_(*(columns[field].icontains(query.keyword, autoescape=True)
                                for field in query.keyword_fields)))

    for field in query.order_by:
        column = columns[field.removeprefix("-")]
        stmt = stmt.order_by(column.desc() if field.startswith("-") else column.asc())
    return stmt
