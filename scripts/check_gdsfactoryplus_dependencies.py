"""Check a PDK or sample project's declared gdsfactoryplus requirements."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib


GDSFACTORYPLUS_PIN_ERROR = (
    "gdsfactoryplus must be unpinned. Use a bare requirement or a compatible "
    "version range."
)


def has_gdsfactoryplus_pin(requirement: str) -> bool:
    """Detect exact pins and direct references on gdsfactoryplus requirements."""
    match = re.fullmatch(r"\s*([\w.-]+)(?:\s*\[[^\]]*\])?\s*(.*)", requirement)
    if match is None or match[1].lower() != "gdsfactoryplus":
        return False

    if match[2].startswith("@"):
        return True

    specifiers = match[2].split(";", 1)[0].strip().strip("()")
    return any(
        specifier.startswith("===")
        or (specifier.startswith("==") and not specifier.endswith(".*"))
        for specifier in map(str.strip, specifiers.split(","))
    )


def check_dependency_declarations(config: dict[str, Any]) -> list[str]:
    """Check project requirements and uv constraints without reading lockfiles."""
    project = config.get("project", {})
    uv = config.get("tool", {}).get("uv", {})
    sections = {
        "build-system.requires": config.get("build-system", {}).get("requires", []),
        "project.dependencies": project.get("dependencies", []),
        **{
            f"project.optional-dependencies.{group}": requirements
            for group, requirements in project.get("optional-dependencies", {}).items()
        },
        **{
            f"dependency-groups.{group}": requirements
            for group, requirements in config.get("dependency-groups", {}).items()
        },
        **{
            f"tool.uv.{key}": uv.get(key, [])
            for key in (
                "build-constraint-dependencies",
                "constraint-dependencies",
                "override-dependencies",
                "dev-dependencies",
            )
        },
    }
    errors = [
        f"pyproject.toml {section}: {GDSFACTORYPLUS_PIN_ERROR}"
        for section, requirements in sections.items()
        if any(
            isinstance(item, str) and has_gdsfactoryplus_pin(item)
            for item in requirements
        )
    ]
    for package, source in uv.get("sources", {}).items():
        if package.lower() != "gdsfactoryplus":
            continue
        sources = source if isinstance(source, list) else [source]
        if any(
            isinstance(entry, dict) and {"git", "url", "path"} & entry.keys()
            for entry in sources
        ):
            errors.append(
                f"pyproject.toml tool.uv.sources.{package}: {GDSFACTORYPLUS_PIN_ERROR}"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pyproject", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.pyproject.open("rb") as source:
            errors = check_dependency_declarations(tomllib.load(source))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{args.pyproject}: {error}\n")
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
