from pathlib import Path

import pytest

from llm_gateway.prompts import PromptError, load_prompts, parse_prompt

REPO_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"

GOOD = """
name: greet
version: 2
route: default
max_tokens: 50
variables: [who]
messages:
  - role: system
    content: Be brief.
  - role: user
    content: "Say hello to {{ who }}."
examples:
  - who: Sam
"""


def test_render_fills_placeholders():
    p = parse_prompt(GOOD, source="greet.yaml", expected_name="greet")
    assert p.version == 2 and len(p.sha) == 12
    assert p.render({"who": "Sam"})[1] == {"role": "user", "content": "Say hello to Sam."}


def test_values_are_not_expanded_twice():
    p = parse_prompt(GOOD, source="greet.yaml")
    assert p.render({"who": "{{ who }}"})[1]["content"] == "Say hello to {{ who }}."


@pytest.mark.parametrize(
    "variables, message",
    [
        ({}, "missing"),
        ({"who": "a", "x": "b"}, "unexpected"),
        ({"who": 3}, "must be a string"),
    ],
)
def test_render_rejects_wrong_variables(variables, message):
    p = parse_prompt(GOOD, source="greet.yaml")
    with pytest.raises(PromptError, match=message):
        p.render(variables)


@pytest.mark.parametrize(
    "old, new, message",
    [
        ("name: greet", "name: other", "must match the file name"),
        ("version: 2", "version: 0", "version"),
        ("variables: [who]", "variables: [who, extra]", "do not match"),
        ("variables: [who]", "variables: []", "do not match"),
        ("role: system", "role: tool", "bad role"),
        ("  - who: Sam", "  - nobody: Sam", "examples"),
        ("max_tokens: 50", "max_tokens: 50\nfoo: 1", "unknown key"),
    ],
)
def test_invalid_prompts_are_rejected(old, new, message):
    with pytest.raises(PromptError, match=message):
        parse_prompt(GOOD.replace(old, new), source="greet.yaml", expected_name="greet")


def test_sha_changes_with_content():
    a = parse_prompt(GOOD, source="a")
    b = parse_prompt(GOOD.replace("Be brief.", "Be very brief."), source="b")
    assert a.sha != b.sha


def test_repository_prompts_all_load_and_render_their_examples():
    prompts = load_prompts(REPO_PROMPTS)
    assert {"summarize-ticket", "classify-intent"} <= set(prompts)
    for prompt in prompts.values():
        assert prompt.examples, f"{prompt.name} should have at least one example"
        for example in prompt.examples:
            prompt.render(example)
