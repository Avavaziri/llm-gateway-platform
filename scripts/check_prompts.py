"""CI gate for prompts: they are code, so they get checked like code.

  python scripts/check_prompts.py                    # validate every prompt
  python scripts/check_prompts.py --base origin/main # also require version bumps

Checks: every file parses and renders its examples; every prompt's route exists in the
chart's CI routes; and, against --base, a changed prompt has a higher version and a new
prompt starts at 1. Exits non-zero with one line per problem.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway" / "src"))

from llm_gateway.prompts import PromptError, load_prompts, parse_prompt  # noqa: E402

PROMPTS = ROOT / "prompts"
ROUTES_FROM = ROOT / "charts" / "llm-gateway" / "ci" / "fakes-values.yaml"


GIT = shutil.which("git") or "git"


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - git with our own arguments
        [GIT, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def version_problems(base: str) -> list[str]:
    diff = git("diff", "--name-status", f"{base}...HEAD", "--", "prompts/")
    if diff.returncode != 0:
        return [f"cannot diff against {base}: {diff.stderr.strip()}"]
    problems = []
    for line in diff.stdout.splitlines():
        status, *paths = line.split("\t")
        path = paths[-1]
        if not path.endswith(".yaml") or status.startswith("D"):
            continue
        name = Path(path).stem
        new = parse_prompt(
            (ROOT / path).read_text(encoding="utf-8"), source=path, expected_name=name
        )
        old_path = paths[0]
        old_text = git("show", f"{base}:{old_path}")
        if status.startswith("A") or old_text.returncode != 0:
            if new.version != 1:
                problems.append(f"{path}: a new prompt starts at version 1, not {new.version}")
            continue
        old = parse_prompt(old_text.stdout, source=f"{base}:{old_path}")
        if new.sha != old.sha and new.version <= old.version:
            problems.append(
                f"{path}: content changed but version is still {new.version} "
                f"(base has {old.version}); bump it to {old.version + 1}"
            )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", help="git ref to compare against, e.g. origin/main")
    args = parser.parse_args()

    problems: list[str] = []
    try:
        prompts = load_prompts(PROMPTS)
    except PromptError as exc:
        print(f"FAIL {exc}")
        return 1
    routes = set(yaml.safe_load(ROUTES_FROM.read_text(encoding="utf-8"))["config"]["routes"])
    for prompt in prompts.values():
        if prompt.route not in routes:
            problems.append(
                f"prompts/{prompt.name}.yaml: route {prompt.route!r} is not one of "
                f"the chart routes {sorted(routes)}"
            )
    if args.base:
        problems += version_problems(args.base)

    for problem in problems:
        print(f"FAIL {problem}")
    if not problems:
        print(
            f"OK {len(prompts)} prompts: "
            + ", ".join(f"{p.name} v{p.version} ({p.sha})" for p in prompts.values())
        )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
