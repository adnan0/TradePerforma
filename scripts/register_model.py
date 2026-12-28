"""Enter a recorded search model in the MLflow model register.

Usage: python scripts/register_model.py RUN_NAME champion|challenger ADDRESS_OF_THE_FILES
champion: the model in use. challenger: a model that was compared with it.
"""
import sys

from trade_performer.infrastructure.tracking import open_tracking

MODEL = "search-model"


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("champion", "challenger"):
        print(__doc__)
        return 2
    name, alias, address = argv
    client = open_tracking("search-model-comparison").MlflowClient()
    experiments = [e.experiment_id for e in client.search_experiments()]
    runs = client.search_runs(experiments, f"attributes.run_name = '{name}'", max_results=1)
    if not runs:
        print(f"There is no run named {name}.")
        return 2
    run = runs[0]       # The newest run with this name
    accepted = run.data.tags.get("accepted", "not compared")
    if alias == "champion" and accepted == "false":
        print(f"{name} was not accepted, so it cannot become the champion.")
        return 1
    if not client.search_registered_models(f"name = '{MODEL}'"):
        client.create_registered_model(MODEL)
    version = client.create_model_version(
        MODEL, address, run.info.run_id, tags={"accepted": accepted}, description=name
    ).version
    client.set_registered_model_alias(MODEL, alias, version)
    print(f"{MODEL} version {version} ({name}) is the {alias}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
