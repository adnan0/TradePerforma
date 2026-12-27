"""Check retrieval against tests/evaluation/retrieval_questions.yaml and suggest MIN_SIMILARITY."""
import sys

import yaml

from trade_performer.application.use_cases.research import Research
from trade_performer.infrastructure.config.settings import ROOT, get_settings
from trade_performer.infrastructure.llm.embeddings import make_embedder
from trade_performer.infrastructure.persistence.database import Database


def main() -> int:
    s = get_settings()
    research = Research(Database(s.database_url.get_secret_value()), make_embedder(s), s.path(s.faiss_index_path))
    questions = yaml.safe_load((ROOT / "tests" / "evaluation" / "retrieval_questions.yaml").read_text(encoding="utf-8"))
    answered, first, any_six, scores, noise = 0, 0, 0, [], []
    for item in questions:
        found = research.search(item["q"])
        if item["expect"] == "none":
            noise.append(found[0].similarity)
            print(f"  none        {found[0].similarity:.3f}  {item['q']}")
            continue
        answered += 1
        ranks = [i for i, e in enumerate(found, 1) if item["expect"].lower() in e.title.lower()]
        first += ranks[:1] == [1]
        any_six += bool(ranks)
        scores.append(max((e.similarity for e in found if item["expect"].lower() in e.title.lower()), default=0.0))
        print(f"  rank {ranks[0] if ranks else '-':<6} {scores[-1]:.3f}  {item['q']}")
    print(f"Right paper first: {first}/{answered}. Right paper in the first six: {any_six}/{answered}.")
    print(f"Lowest score of a right answer {min(scores):.3f}. Highest score of an off-topic question {max(noise):.3f}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
