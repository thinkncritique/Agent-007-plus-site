"""The warehouse model: every value carries its source and a status.

status:
  ok        - taken from a customer file, a chat answer or SAP S/4HANA
  assumed   - filled from a template default or a rule; must be confirmed
  missing   - not known; the agent has to ask
  conflict  - sources disagree; a person decides (used from milestone 2 on)
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

OK, ASSUMED, MISSING, CONFLICT = "ok", "assumed", "missing", "conflict"


@dataclass
class Value:
    value: Any
    source: str
    status: str = OK
    note: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        v = self.value.isoformat() if isinstance(self.value, (dt.date, dt.datetime)) else self.value
        d = {"value": v, "source": self.source, "status": self.status}
        if self.note:
            d["note"] = self.note
        return d


def ok(value, source, note=None) -> Value:
    return Value(value, source, OK, note)


def assumed(value, source, note=None) -> Value:
    return Value(value, source, ASSUMED, note)


def missing(source="not in any file", note=None) -> Value:
    return Value(None, source, MISSING, note)


@dataclass
class Record:
    """A product, area, bin or stock line: a key plus labelled fields."""
    key: str
    fields: Dict[str, Value] = field(default_factory=dict)

    def __getitem__(self, name: str) -> Value:
        return self.fields[name]

    def get(self, name: str) -> Optional[Value]:
        return self.fields.get(name)

    def to_dict(self) -> Dict[str, Any]:
        return {name: v.to_dict() for name, v in self.fields.items()}


@dataclass
class Question:
    id: str
    about: str  # e.g. "product MM-400"
    field: str
    text: str
    suggestion: Optional[str] = None

    def to_dict(self):
        d = {"id": self.id, "about": self.about, "field": self.field, "text": self.text}
        if self.suggestion:
            d["suggestion"] = self.suggestion
        return d


@dataclass
class WarehouseModel:
    site: Dict[str, Value]
    products: Dict[str, Record] = field(default_factory=dict)
    areas: Dict[str, Record] = field(default_factory=dict)
    bins: Dict[str, Record] = field(default_factory=dict)
    stock: List[Record] = field(default_factory=list)
    questions: List[Question] = field(default_factory=list)
    file_notes: List[str] = field(default_factory=list)
    version: int = 1

    def all_values(self):
        for name, v in self.site.items():
            yield ("site", name, v)
        for group, records in (("product", self.products.values()), ("area", self.areas.values()),
                               ("bin", self.bins.values()), ("stock", self.stock)):
            for rec in records:
                for name, v in rec.fields.items():
                    yield (f"{group} {rec.key}", name, v)

    def summary(self) -> Dict[str, int]:
        counts = {OK: 0, ASSUMED: 0, MISSING: 0, CONFLICT: 0}
        for _, _, v in self.all_values():
            counts[v.status] = counts.get(v.status, 0) + 1
        return counts

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "site": {k: v.to_dict() for k, v in self.site.items()},
            "summary": self.summary(),
            "products": {k: r.to_dict() for k, r in self.products.items()},
            "areas": {k: r.to_dict() for k, r in self.areas.items()},
            "bins": {k: r.to_dict() for k, r in self.bins.items()},
            "stock": [r.to_dict() for r in self.stock],
            "openQuestions": [q.to_dict() for q in self.questions],
            "fileNotes": self.file_notes,
        }
