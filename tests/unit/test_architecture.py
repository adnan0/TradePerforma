"""The parts of the program know each other in one direction only: domain <- application <- presenters, infrastructure, agent <- api, ui, views. Only `bootstrap` connects them."""
import ast

import pytest

from trade_performer.infrastructure.config.settings import ROOT

SOURCE = ROOT / "src" / "trade_performer"
MAY_IMPORT = {
    "domain": {"domain"},
    "application": {"domain", "application"},
    "presenters": {"domain", "application", "presenters"},
    "infrastructure": {"domain", "application", "infrastructure"},
    "agent": {"domain", "application", "agent"},
    "api": {"domain", "application", "presenters", "bootstrap", "api"},
    "ui": {"domain", "application", "presenters", "bootstrap", "ui"},
    "views": {"domain", "application", "presenters", "bootstrap", "ui"},
}
INNER = {"domain", "application", "presenters"}                 # These work without any of the packages below
OUTSIDE = {"streamlit", "fastapi", "starlette", "uvicorn", "altair", "pandas", "sqlalchemy", "psycopg", "alembic", "httpx", "requests", "faiss", "fastembed", "pymupdf",
           "langchain_core", "langgraph", "mlflow", "yaml", "dotenv", "pydantic_settings"}
DATABASE = {"sqlalchemy", "psycopg", "alembic"}                 # Only the infrastructure talks to the database
START = {"api/__main__.py"}                                     # Starts the program, so it reads the settings


def files():
    """Each file with its part and its name."""
    for part in MAY_IMPORT:
        folder = ROOT / "views" if part == "views" else SOURCE / part
        for file in folder.rglob("*.py"):
            yield part, file.relative_to(folder.parent).as_posix(), file
    yield "views", "app.py", ROOT / "app.py"


def imports(text, package=()):
    """The modules that a program text imports, with the full name also for `from ..errors import`."""
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            yield from (x.name for x in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else ()
            name = ".".join((*base, *(node.module or "").split("."))).strip(".")
            yield from ([name] if name.count(".") or not node.level else [f"{name}.{x.name}" for x in node.names])


def is_wrong(part, module):
    first, _, rest = module.partition(".")
    if first == "trade_performer":
        return bool(rest) and rest.split(".")[0] not in MAY_IMPORT[part]
    return first in OUTSIDE and part in INNER or first in DATABASE and part != "infrastructure"


def test_each_part_imports_only_what_it_may_know():
    wrong, seen = set(), set()
    for part, name, file in files():
        seen.add(part)
        package = () if part == "views" else ("trade_performer", *name.split("/")[:-1])
        wrong |= {(name, module) for module in imports(file.read_text(encoding="utf-8"), package) if name not in START and is_wrong(part, module)}
    assert wrong == set() and seen == set(MAY_IMPORT)


@pytest.mark.parametrize("part,line,wrong", [
    ("application", "from trade_performer.infrastructure.persistence import repository", True), ("application", "from ...infrastructure.llm.chat import make_chat_models", True),
    ("application", "from sqlalchemy import select", True), ("application", "from ..errors import AppError", False), ("domain", "from ...application.errors import AppError", True),
    ("agent", "import sqlalchemy.orm", True), ("agent", "from langgraph.graph import START", False), ("infrastructure", "from sqlalchemy import select", False),
    ("infrastructure", "from trade_performer.bootstrap import build", True), ("views", "from trade_performer.infrastructure.persistence import repository", True),
    ("ui", "from trade_performer.bootstrap import App", False), ("ui", "import streamlit", False), ("presenters", "import pandas", True)])
def test_the_check_finds_a_wrong_import(part, line, wrong):
    [module] = imports(line, ("trade_performer", part, "use_cases"))
    assert is_wrong(part, module) is wrong


def test_pages_and_the_assistant_do_not_reach_around_the_use_cases():
    """`App` also holds the database and the sources of prices. They are there for scripts and tests."""
    for part, name, file in files():
        if part in ("api", "ui", "views"):
            used = {n.attr for n in ast.walk(ast.parse(file.read_text(encoding="utf-8"))) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "app"}
            assert used.isdisjoint({"db", "router", "toolbox"}), name
