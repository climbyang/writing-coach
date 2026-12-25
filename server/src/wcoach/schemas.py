"""Reply shapes for strict tool calls.

DeepSeek's strict mode needs every property required and no extra ones, and has no null
type or array lengths, so "not assessable" is level -1 and counts are checked in code.
"""
from __future__ import annotations

from wcoach.habits import HABITS
from wcoach.moves import MOVES
from wcoach.rubric import CRITERIA, Genre

_TEXT = {"type": "string"}


def _obj(**props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}


def _list(item: dict) -> dict:
    return {"type": "array", "items": item}


def _one_of(*values: str) -> dict:
    return {"type": "string", "enum": list(values)}


def assessment(genre: Genre) -> dict:
    spec = CRITERIA[genre]
    return _obj(
        criteria=_list(_obj(
            id=_one_of(*(c.id for c in spec)), evidence=_list(_obj(quote=_TEXT)), reason=_TEXT,
            level={"type": "integer", "minimum": -1, "maximum": max(c.max for c in spec)})),
        strengths=_list(_obj(quote=_TEXT, comment=_TEXT)),
        priorities=_list(_obj(skill=_TEXT, kind=_one_of("mechanical", "thinking"), quote=_TEXT,
                              why=_TEXT, goal=_TEXT)),
        fact_flags=_list(_obj(quote=_TEXT, note=_TEXT)),
        moves=_list(_obj(id=_one_of(*(m.id for m in MOVES[genre])), shown={"type": "boolean"},
                         quote=_TEXT)),
        summary=_TEXT, parent_summary=_TEXT)


SCAN = _obj(errors=_list(_obj(habit=_one_of(*HABITS), quote=_TEXT, fix=_TEXT)))
OPENING = _obj(intro=_TEXT, task=_TEXT, starter=_TEXT, hints=_list(_TEXT))
VERDICT = _obj(verdict=_one_of("correct", "partly_correct", "try_again"), feedback=_TEXT,
               next_prompt=_TEXT)
