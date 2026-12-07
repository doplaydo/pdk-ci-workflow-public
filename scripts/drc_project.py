"""Resolve the CI DRC project for gfp 2.x and print its slug.

gfp 2.x picks the DRC deck from a project in the API key's org, not from
the PDK name. CI passes the project with ``gfp check drc --project <slug>``
so no CI identifier is written to a pyproject.toml that ships to users.

If the project does not exist yet it is created with the portal PDK whose
package names contain ``--distribution`` (default: the ``[project]`` name in
./pyproject.toml). A project keeps the deck of the PDK it was created with,
so callers must pick a slug that only one PDK uses.

Prints nothing and exits 0 when the installed gdsfactoryplus is older than
2.0, which needs no project. Errors go to stderr as GitHub ``::error::``
lines, so stdout carries only the slug.

With ``--process`` it prints ``<slug><TAB><process>`` instead: the slug and the
DRC process (flavour) to pass to ``gfp check drc --process`` (empty for the
deck default), so one call resolves both. The process comes from
``GFP_DRC_PROCESS`` or ``[tool.gdsfactoryplus.drc] process`` in
./pyproject.toml, the same settings gfp reads. It is checked against the
flavours the project's deck offers:

- a process the deck does not offer, or no process for a deck that requires
  one, is an error;
- no process for a deck with several flavours is a warning, because the deck
  then silently checks its default flavour;
- the deck and process that will run go to the job summary.

If the deck service cannot be reached, the configured process is printed
unchecked with a warning, so DRC still runs.
"""

import argparse
import importlib.metadata
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

import tomllib

API = "https://api.gdsfactory.com/api/portal/sdk"
DECK_API = os.environ.get("GFP_DECK_API", "https://dodeck.gdsfactory.com")
PROCESS_SETTING = "[tool.gdsfactoryplus.drc] process"


class DrcProjectError(Exception):
    pass


def normalize(name: str) -> str:
    """PEP 503 distribution-name normalization."""
    return re.sub(r"[-_.]+", "-", name).lower()


def needs_project() -> bool:
    try:
        version = importlib.metadata.version("gdsfactoryplus")
    except importlib.metadata.PackageNotFoundError:
        return False
    return int(version.split(".")[0]) >= 2


def _request(path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        f"{API}/{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "x-api-key": os.environ["GFP_API_KEY"],
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def exists(slug: str) -> bool:
    try:
        _request(f"v2/projects/get_by_slug?{urllib.parse.urlencode({'slug': slug})}")
    except urllib.error.HTTPError:
        return False
    return True


def pdk_id(distribution: str) -> str:
    for pdk in _request("v1/pdks/list").get("data", []):
        if normalize(distribution) in map(normalize, pdk.get("package_names", [])):
            return pdk["id"]
    raise DrcProjectError(f"No DRC PDK for {distribution} is available to this API key")


def ensure(slug: str, distribution: str) -> str:
    if exists(slug):
        return slug
    pdk = pdk_id(distribution)
    try:
        response = _request(
            "v2/projects/create", {"name": slug, "slug": slug, "pdk_id": pdk}
        )
    except urllib.error.HTTPError as error:
        response = error.read().decode(errors="replace")
    # Re-check rather than parse: a parallel CI job may have created it first.
    if not exists(slug):
        raise DrcProjectError(f"Creating DRC project {slug} failed: {response}")
    return slug


def root_distribution() -> str:
    try:
        with open("pyproject.toml", "rb") as file:
            return tomllib.load(file)["project"]["name"]
    except (OSError, KeyError) as error:
        raise DrcProjectError("pyproject.toml has no [project] name") from error


def configured_process() -> tuple[str, str]:
    """Return the configured DRC process and where it came from."""
    if process := os.environ.get("GFP_DRC_PROCESS", "").strip():
        return process, "GFP_DRC_PROCESS"
    try:
        with open("pyproject.toml", "rb") as file:
            settings = tomllib.load(file)
    except OSError:
        return "", ""
    drc = settings.get("tool", {}).get("gdsfactoryplus", {}).get("drc", {})
    process = str(drc.get("process") or "").strip()
    return process, PROCESS_SETTING if process else ""


def _obj(value: object, what: str, *, required: bool = False) -> dict:
    """Return a JSON object; None counts as empty unless required. Else TypeError."""
    if value is None and not required:
        return {}
    if not isinstance(value, dict):
        raise TypeError(f"unexpected {what}: {type(value).__name__}")
    return value


def project_deck(slug: str) -> str:
    query = urllib.parse.urlencode({"slug": slug})
    body = _obj(_request(f"v2/projects/get_by_slug?{query}"), "project response")
    project = _obj(body.get("data"), "project data")
    deck = _obj(project.get("pdk_settings"), "pdk_settings").get("drc_name")
    return deck if isinstance(deck, str) else ""


def deck_schema(deck: str) -> dict:
    request = urllib.request.Request(
        f"{DECK_API}/v2/decks/{urllib.parse.quote(deck)}/config-schema",
        headers={"x-api-key": os.environ["GFP_API_KEY"]},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = _obj(
            json.loads(response.read() or b"null"), "deck response", required=True
        )
    # A missing schema must not read as "this deck has no flavours".
    return _obj(body.get("schema"), "deck schema", required=True)


def process_options(schema: dict) -> tuple[list[str], str, bool]:
    """Return the deck's process choices, its default, and whether it is required.

    A schema of an unexpected shape raises TypeError, never AttributeError.
    """
    field = _obj(_obj(schema.get("properties"), "properties").get("process"), "process")
    if not field:
        return [], "", False
    defs = _obj(schema.get("$defs"), "$defs")
    refs = [field.get("$ref")]
    any_of = field.get("anyOf") or []
    if not isinstance(any_of, list):
        raise TypeError("unexpected anyOf")
    refs += [_obj(option, "anyOf entry").get("$ref") for option in any_of]
    choices = field.get("enum") or []
    for ref in refs:
        if isinstance(ref, str) and not choices:
            choices = (
                _obj(defs.get(ref.rsplit("/", 1)[-1]), "$defs entry").get("enum") or []
            )
    if not isinstance(choices, list):
        raise TypeError("unexpected process enum")
    required = schema.get("required") or []
    if not isinstance(required, list):
        raise TypeError("unexpected required")
    return (
        [str(c) for c in choices],
        str(field.get("default") or ""),
        "process" in required,
    )


def summarize(line: str) -> None:
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(f"{line}\n\n")


def resolve_process(slug: str) -> str:
    """Check the configured process against the project's deck and return it."""
    process, source = configured_process()
    try:
        deck = project_deck(slug)
        if not deck:
            raise DrcProjectError(f"project {slug} reports no DRC deck")
        choices, default, required = process_options(deck_schema(deck))
    except (DrcProjectError, OSError, ValueError, TypeError) as error:
        # OSError: URLError/HTTPError and timeouts. ValueError: bad JSON.
        # TypeError: a response of an unexpected shape.
        print(
            f"::warning::Could not read the DRC deck of {slug} ({error}); "
            f"running with process {process or '(deck default)'} unchecked.",
            file=sys.stderr,
        )
        summarize(
            f"DRC project `{slug}`: process `{process or 'deck default'}` (unchecked)."
        )
        return process
    offered = ", ".join(choices)
    if process and choices and process not in choices:
        raise DrcProjectError(
            f"DRC process {process!r} ({source}) is not offered by deck {deck!r}. "
            f"Choose one of: {offered}"
        )
    if process and not choices:
        raise DrcProjectError(
            f"DRC deck {deck!r} has no process option, but {source} sets {process!r}. "
            "Remove the setting."
        )
    if not process and required:
        raise DrcProjectError(
            f"DRC deck {deck!r} needs a process. Set {PROCESS_SETTING} to one of: {offered}"
        )
    if not process and len(choices) > 1:
        print(
            f"::warning::DRC deck {deck!r} has several flavours ({offered}) and no "
            f"process is set, so it checks its default {default!r}. Set "
            f"{PROCESS_SETTING} to the flavour this PDK targets.",
            file=sys.stderr,
        )
    shown = process or (f"{default} (deck default)" if default else "none")
    summarize(f"DRC deck `{deck}`, process `{shown}`.")
    return process


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--distribution")
    parser.add_argument(
        "--process",
        action="store_true",
        help="print '<slug><TAB><process>': the slug and the checked DRC process",
    )
    args = parser.parse_args()
    if not needs_project():
        return
    try:
        if not os.environ.get("GFP_API_KEY"):
            raise DrcProjectError(
                "GFP_API_KEY is not set; gfp 2.x DRC needs it to resolve a project"
            )
        slug = ensure(args.slug.lower(), args.distribution or root_distribution())
        print(f"{slug}\t{resolve_process(slug)}" if args.process else slug)
    except (DrcProjectError, urllib.error.URLError) as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
