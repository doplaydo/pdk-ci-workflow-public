"""Resolve all-cells CI exclusions and run the resulting cloud DRC selection."""

import argparse
import json
import os
from pathlib import Path

import tomllib
from drc_project import project_deck, summarize


def prepare(project: str, process: str, selection: Path) -> None:
    selection.unlink(missing_ok=True)
    with Path("pyproject.toml").open("rb") as file:
        settings = tomllib.load(file)
    drc = settings.get("tool", {}).get("pdk-ci-workflow", {}).get("drc", {})
    excluded = drc.get("exclude_rules", [])
    if not isinstance(excluded, list) or any(
        not isinstance(name, str) or not name or name != name.strip()
        for name in excluded
    ):
        raise ValueError("DRC exclude_rules must be a list of non-empty rule IDs")
    if not excluded:
        return
    if len(set(excluded)) != len(excluded):
        raise ValueError("DRC exclude_rules contains duplicate rule IDs")
    if not project:
        raise ValueError("DRC exclude_rules requires a GDSFactory+ 2.x DRC project")

    import httpx

    deck = project_deck(project)
    if not deck:
        raise ValueError(f"DRC project {project} has no deck")
    params = {"deck": deck}
    if process:
        params["process"] = process
    response = httpx.get(
        f"{api_host()}/api/drc/sdk/v1/rules/list",
        params=params,
        headers={"x-api-key": os.environ["GFP_API_KEY"]},
        timeout=30,
    )
    response.raise_for_status()
    catalog = {rule["name"] for rule in response.json()["rules"]}
    unknown = set(excluded) - catalog
    if unknown:
        raise ValueError(
            f"DRC rule IDs absent from {deck}: {', '.join(sorted(unknown))}"
        )
    included = sorted(catalog - set(excluded))
    if not included:
        raise ValueError(f"DRC exclude_rules would disable every rule in {deck}")
    selection.write_text(
        json.dumps({"included": included, "excluded": sorted(excluded)}) + "\n",
        encoding="utf-8",
    )
    summarize(
        f"All-cells DRC selected {len(included)} of {len(catalog)} rules from `{deck}`. "
        f"Excluded rules: {', '.join(f'`{name}`' for name in sorted(excluded))}."
    )


def api_host() -> str:
    return (os.environ.get("GFP_API_HOST") or "https://api.gdsfactory.com").rstrip("/")


def run(
    project: str, process: str, selection: Path, layout: Path, output: Path
) -> None:
    import httpx
    from gdsfactoryplus.check import check_drc
    from gdsfactoryplus.cli.check import DEFAULT_TIMEOUT_SECONDS, wait_for_drc_report

    rules = json.loads(selection.read_text(encoding="utf-8"))
    if not rules["included"]:
        raise ValueError("The DRC rule selection is empty")
    print(f"Running {len(rules['included'])} DRC rules on {layout.name}.", flush=True)
    print(f"Excluded rules: {', '.join(rules['excluded'])}", flush=True)
    key = os.environ["GFP_API_KEY"]
    host = api_host()
    os.environ["GFP_API_HOST"] = host
    submission = check_drc(
        str(layout),
        project,
        key,
        process=process or None,
        builtin_rule_names=rules["included"],
    )
    with httpx.Client(
        base_url=host, headers={"x-api-key": key}, timeout=60, follow_redirects=True
    ) as client:
        report = wait_for_drc_report(
            client, submission, project, timeout=DEFAULT_TIMEOUT_SECONDS
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(report)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    select = commands.add_parser("prepare")
    execute = commands.add_parser("run")
    for command in (select, execute):
        command.add_argument("project")
        command.add_argument("process")
        command.add_argument("selection", type=Path)
    execute.add_argument("layout", type=Path)
    execute.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.project, args.process, args.selection)
        else:
            run(args.project, args.process, args.selection, args.layout, args.output)
    except (KeyError, RuntimeError, TimeoutError, OSError, ValueError) as error:
        parser.exit(1, f"DRC error: {error}\n")


if __name__ == "__main__":
    main()
