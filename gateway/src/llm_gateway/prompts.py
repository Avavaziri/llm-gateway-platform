"""Prompts live in git as YAML files, one per prompt, each with a version number.

A prompt change is a pull request: reviewers see the diff, CI checks the version was
bumped, and every trace records the name, version and content hash that produced it.
Templates support only `{{ variable }}` placeholders, so a prompt cannot run code.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PLACEHOLDER = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
ROLES = ("system", "user", "assistant")
KEYS = {
    "name",
    "version",
    "description",
    "route",
    "max_tokens",
    "temperature",
    "variables",
    "messages",
    "examples",
}


class PromptError(ValueError):
    """A prompt file is invalid, or a prompt was called with the wrong variables."""


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    description: str
    route: str
    max_tokens: int
    temperature: float | None
    variables: tuple[str, ...]
    messages: tuple[tuple[str, str], ...]
    examples: tuple[dict[str, str], ...]
    sha: str

    def render(self, variables: dict[str, Any]) -> list[dict[str, str]]:
        given = set(variables)
        missing = set(self.variables) - given
        extra = given - set(self.variables)
        if missing or extra:
            parts = []
            if missing:
                parts.append(f"missing {sorted(missing)}")
            if extra:
                parts.append(f"unexpected {sorted(extra)}")
            raise PromptError(f"prompt {self.name!r}: " + ", ".join(parts))
        for key, value in variables.items():
            if not isinstance(value, str):
                raise PromptError(f"prompt {self.name!r}: variable {key!r} must be a string")

        def fill(text: str) -> str:
            # Single pass: a value that itself contains {{ x }} is not expanded again.
            return PLACEHOLDER.sub(lambda m: variables[m.group(1)], text)

        return [{"role": role, "content": fill(content)} for role, content in self.messages]


def parse_prompt(text: str, *, source: str, expected_name: str | None = None) -> Prompt:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PromptError(f"{source}: not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise PromptError(f"{source}: must be a mapping")
    unknown = set(data) - KEYS
    if unknown:
        raise PromptError(f"{source}: unknown key(s) {sorted(unknown)}")
    for key in ("name", "version", "route", "max_tokens", "messages"):
        if key not in data:
            raise PromptError(f"{source}: missing {key!r}")

    name = data["name"]
    if not isinstance(name, str) or not NAME.match(name):
        raise PromptError(f"{source}: name must be lowercase letters, digits and dashes")
    if expected_name is not None and name != expected_name:
        raise PromptError(f"{source}: name {name!r} must match the file name {expected_name!r}")
    version = data["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise PromptError(f"{source}: version must be a whole number from 1")
    max_tokens = data["max_tokens"]
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
        raise PromptError(f"{source}: max_tokens must be a positive whole number")
    temperature = data.get("temperature")
    if temperature is not None and (
        isinstance(temperature, bool)
        or not isinstance(temperature, int | float)
        or not 0 <= temperature <= 2
    ):
        raise PromptError(f"{source}: temperature must be between 0 and 2")

    raw_messages = data["messages"]
    if not isinstance(raw_messages, list) or not raw_messages:
        raise PromptError(f"{source}: messages must be a non-empty list")
    messages = []
    for i, m in enumerate(raw_messages):
        if not isinstance(m, dict) or set(m) != {"role", "content"}:
            raise PromptError(f"{source}: messages[{i}] needs exactly 'role' and 'content'")
        if m["role"] not in ROLES or not isinstance(m["content"], str):
            raise PromptError(f"{source}: messages[{i}] has a bad role or non-text content")
        messages.append((m["role"], m["content"]))

    declared = data.get("variables") or []
    if not isinstance(declared, list) or not all(isinstance(v, str) for v in declared):
        raise PromptError(f"{source}: variables must be a list of names")
    used = {v for _, c in messages for v in PLACEHOLDER.findall(c)}
    if set(declared) != used:
        raise PromptError(
            f"{source}: declared variables {sorted(declared)} do not match the "
            f"placeholders used {sorted(used)}"
        )

    examples = data.get("examples") or []
    if not isinstance(examples, list):
        raise PromptError(f"{source}: examples must be a list")

    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    prompt = Prompt(
        name=name,
        version=version,
        description=str(data.get("description", "")),
        route=str(data["route"]),
        max_tokens=max_tokens,
        temperature=float(temperature) if temperature is not None else None,
        variables=tuple(declared),
        messages=tuple(messages),
        examples=tuple(examples),
        sha=sha,
    )
    for i, example in enumerate(examples):
        if not isinstance(example, dict):
            raise PromptError(f"{source}: examples[{i}] must be a mapping")
        try:
            prompt.render(example)
        except PromptError as exc:
            raise PromptError(f"{source}: examples[{i}]: {exc}") from exc
    return prompt


def load_prompts(directory: str | Path) -> dict[str, Prompt]:
    root = Path(directory)
    if not root.is_dir():
        raise PromptError(f"prompts directory {root} does not exist")
    prompts: dict[str, Prompt] = {}
    for path in sorted(root.glob("*.yaml")):
        prompt = parse_prompt(
            path.read_text(encoding="utf-8"), source=str(path), expected_name=path.stem
        )
        prompts[prompt.name] = prompt
    return prompts
