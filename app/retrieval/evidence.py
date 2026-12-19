"""The common evidence wire format. Each consumer controls disclosure and budgets."""
from typing import Literal

from pydantic import BaseModel

Source = Literal["cognition", "memory", "knowledge", "web_search"]


class Evidence(BaseModel):
    id: str
    kind: Source
    text: str
    source: dict
    truncated: bool = False
