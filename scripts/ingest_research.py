"""Load the papers in data/research/catalogue.yaml and rebuild the search index. Safe to run again."""
import sys
import time

import yaml

from trade_performer.application.use_cases.research import DocumentInfo
from trade_performer.bootstrap import make_research
from trade_performer.infrastructure.config.settings import ROOT, get_settings
from trade_performer.infrastructure.llm.embeddings import make_embedder
from trade_performer.infrastructure.persistence.database import Database


def main() -> int:
    settings, folder = get_settings(), ROOT / "data" / "research"
    db = Database(settings.database_url.get_secret_value())
    research = make_research(db, make_embedder(settings), settings.path(settings.faiss_index_path), is_maintainer=True)
    started = time.perf_counter()
    for item in yaml.safe_load((folder / "catalogue.yaml").read_text(encoding="utf-8")):
        path = (folder / item["file"]).resolve()
        if not path.exists():
            print("MISSING     ", item["title"])
            continue
        info = DocumentInfo(item["title"], item["authors"], item["publication"], item["source"], publication_date=item["date"],
                            permission_status=item["permission"])
        document = research.ingest(info, path.read_bytes())
        print(f"{document.status:12}", item["title"], *document.warnings, sep=" | " if document.warnings else " ")
    if research.index_is_current():
        print("The search index is already up to date")
    else:
        print("Building the search index. This can take a few minutes…", flush=True)
        print(f"Indexed {research.rebuild_index()} passages in {time.perf_counter() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
