"""Повторяющиеся задачи: повтор виден в строке и не теряется молча.

Без сети: подставной Todoist держит задачи в памяти. Правку срока он ведёт
себя как настоящий: срок простой датой заменяет правило целиком, и задача
становится разовой; правило повтора («каждое …») оставляет её повторяющейся.

Запуск: python -m pytest tests/test_повтор.py
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from todoist_mcp import core, people

ЛИЧНЫЙ = "p-home"


def _due(string: str, date: str) -> dict[str, Any]:
    повтор = string.startswith(("каждый", "каждое", "каждую", "every"))
    return {"date": date, "string": string, "lang": "ru", "is_recurring": повтор, "timezone": None}


class ПоддельныйTodoist:
    def __init__(self) -> None:
        self.tasks: dict[str, dict[str, Any]] = {}
        self.gets: list[str] = []
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self._n = 0

    def задача(self, content: str, due: dict[str, Any] | None = None,
               parent_id: str | None = None) -> str:
        self._n += 1
        tid = f"t{self._n}"
        self.tasks[tid] = {"id": tid, "content": content, "project_id": ЛИЧНЫЙ,
                           "parent_id": parent_id, "labels": [], "priority": 1,
                           "responsible_uid": None, "due": due}
        return tid

    async def get(self, path: str, params: dict | None = None) -> Any:
        self.gets.append(path)
        if path == "/user":
            return {"id": "1"}
        if path == "/tasks/filter":
            return {"results": list(self.tasks.values())}
        if path.startswith("/tasks/"):
            return self.tasks[path.split("/")[2]]
        if path.startswith("/projects/"):
            return {"id": ЛИЧНЫЙ, "name": "Дом"}
        raise AssertionError(f"неожиданный GET {path}")

    async def get_paginated(self, path: str, params: dict | None = None, **_: Any) -> list:
        params = params or {}
        if path == "/projects":
            return [{"id": ЛИЧНЫЙ, "name": "Дом", "is_shared": False, "workspace_id": None}]
        if path == "/tasks":
            return [t for t in self.tasks.values() if t.get("parent_id") == params.get("parent_id")]
        if path == "/comments":
            return []
        raise AssertionError(f"неожиданный список {path}")

    async def post(self, path: str, json: dict | None = None, **_: Any) -> Any:
        body = dict(json or {})
        self.posts.append((path, body))
        if path == "/tasks":
            due = _due(body["due_string"], "2026-12-20") if body.get("due_string") else None
            return self.tasks[self.задача(body["content"], due)]
        tid = path.split("/")[2]
        task = self.tasks[tid]
        if "due_string" in body:
            s = body.pop("due_string")
            body.pop("due_lang", None)
            task["due"] = None if s == "no date" else _due(s, "2026-12-08")
        task.update(body)
        return task


@pytest.fixture
def todo() -> ПоддельныйTodoist:
    people.забыть()
    return ПоддельныйTodoist()


def run(coro):
    return asyncio.run(coro)


# ── 1. повтор виден ──────────────────────────────────────────────────────────

def test_строка_показывает_повтор_и_правило():
    task = {"id": "t1", "content": "Оплатить связь", "priority": 1, "labels": ["дом"],
            "due": _due("каждое 20 число", "2026-12-20")}
    assert core.brief(task) == "[t1] Оплатить связь — 2026-12-20 🔁 каждое 20 число @дом"


def test_у_разовой_задачи_пометки_нет():
    task = {"id": "t1", "content": "Купить хлеб", "priority": 1,
            "due": _due("20 декабря", "2026-12-20")}
    assert core.brief(task) == "[t1] Купить хлеб — 2026-12-20"
    assert "🔁" not in core.brief({"id": "t2", "content": "Без срока", "due": None})


def test_повтор_без_слов_всё_равно_помечен():
    task = {"id": "t1", "content": "Зарядка", "due": {"date": "2026-12-20", "is_recurring": True}}
    assert core.brief(task) == "[t1] Зарядка — 2026-12-20 🔁"


def test_find_tasks_и_карточка_с_подзадачами_показывают_повтор(todo):
    родитель = todo.задача("Отчёт", _due("каждый пн", "2026-12-07"))
    todo.задача("Собрать цифры", _due("каждый пн", "2026-12-07"), parent_id=родитель)
    todo.задача("Разовое", _due("8 декабря", "2026-12-08"))

    список = run(core.find_tasks(todo, "today"))
    assert "Отчёт — 2026-12-07 🔁 каждый пн" in список
    assert "Разовое — 2026-12-08" in список and "Разовое — 2026-12-08 🔁" not in список

    карточка = run(core.get_task(todo, родитель))
    assert карточка.splitlines()[0] == f"[{родитель}] Отчёт — 2026-12-07 🔁 каждый пн"
    assert "• [t2] Собрать цифры — 2026-12-07 🔁 каждый пн" in карточка


def test_add_task_показывает_повтор_созданной(todo):
    out = run(core.add_task(todo, "Полить цветы", due_string="каждое 20 число"))
    assert out == "Создана задача: [t1] Полить цветы — 2026-12-20 🔁 каждое 20 число"


# ── 2. повтор не теряется молча ──────────────────────────────────────────────

def test_простая_дата_снимает_повтор_и_ответ_об_этом_кричит(todo):
    tid = todo.задача("Оплатить связь", _due("каждое 20 число", "2026-12-20"))
    out = run(core.update_task(todo, tid, due_string="8 декабря"))
    первая, предупреждение = out.split("\n")
    assert первая == f"Обновлено: [{tid}] Оплатить связь — 2026-12-08"
    assert предупреждение.startswith("⚠️ Повтор снят")
    assert "«каждое 20 число»" in предупреждение
    assert "due_string «каждое 20 число»" in предупреждение  # как вернуть


def test_новое_правило_повтора_не_пугает(todo):
    tid = todo.задача("Оплатить связь", _due("каждое 20 число", "2026-12-20"))
    out = run(core.update_task(todo, tid, due_string="каждое 8 число"))
    assert "Повтор снят" not in out
    assert "🔁 каждое 8 число" in out


def test_снятие_срока_у_повторяющейся_тоже_предупреждает(todo):
    tid = todo.задача("Оплатить связь", _due("каждое 20 число", "2026-12-20"))
    out = run(core.update_task(todo, tid, due_string="без даты"))
    assert "— без даты" in out and "Повтор снят" in out


def test_разовую_переносим_без_предупреждения(todo):
    tid = todo.задача("Купить хлеб", _due("20 декабря", "2026-12-20"))
    out = run(core.update_task(todo, tid, due_string="8 декабря"))
    assert out == f"Обновлено: [{tid}] Купить хлеб — 2026-12-08"


def test_без_смены_срока_задачу_лишний_раз_не_читаем(todo):
    tid = todo.задача("Оплатить связь", _due("каждое 20 число", "2026-12-20"))
    out = run(core.update_task(todo, tid, priority=4))
    assert f"/tasks/{tid}" not in todo.gets
    assert out == f"Обновлено: [{tid}] Оплатить связь — 2026-12-20 🔁 каждое 20 число p1"


def test_описание_update_task_говорит_про_повтор():
    from todoist_mcp.tools import TOOLS
    описание = next(t for t in TOOLS if t.name == "update_task").description
    assert "снимает повтор" in описание and "правило повтора" in описание
