"""Rules for the source of the website in `web` that its own tools do not check. ESLint checks which layer may import which (web/eslint.config.mjs)."""
import json
import re

from trade_performer.infrastructure.config.settings import ROOT

WEB = ROOT / "web"
SOURCES = [p for p in (WEB / "src").rglob("*") if p.suffix in {".ts", ".html", ".css", ".scss"} and not p.name.endswith(".spec.ts") and "testing" not in p.parts]


def without_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/|<!--.*?-->|(?<![:\w])//[^\n]*", "", text, flags=re.DOTALL)


def test_the_screens_use_the_words_of_the_industry():
    """The same rule as for the first website."""
    academic = re.compile(r"\b(research|papers?|stud(y|ies)|literature|course project)\b", re.IGNORECASE)
    assert len(SOURCES) > 30
    assert not [f"{p.name}: {found.group()}" for p in SOURCES if (found := academic.search(without_comments(p.read_text(encoding="utf-8"))))]


def test_nothing_comes_from_another_server():
    allowed = ("http://www.w3.org/",)                           # The name of SVG, not an address
    for p in SOURCES:
        found = [x for x in re.findall(r"https?://[^\s\"'`)]+", without_comments(p.read_text(encoding="utf-8"))) if not x.startswith(allowed)]
        assert not found, (p.name, found)


def test_every_package_has_one_exact_version():
    package = json.loads((WEB / "package.json").read_text(encoding="utf-8"))
    versions = package["dependencies"] | package["devDependencies"]
    assert not {name: v for name, v in versions.items() if not re.fullmatch(r"\d+\.\d+\.\d+", v)}


def test_texts_are_never_used_as_html():
    """The one exception are the drawings of the icons, which are part of the program."""
    trusted = [p.name for p in SOURCES if "bypassSecurityTrust" in p.read_text(encoding="utf-8")]
    assert trusted == ["icons.ts"]
    assert not [p.name for p in SOURCES if re.search(r"\[?(inner|outer)HTML\b|insertAdjacentHTML|document\.write", p.read_text(encoding="utf-8"))]
