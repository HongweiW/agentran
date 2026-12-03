"""Loaders and parsers for the NeMo-Skills NOC reasoning recipe (`recipes/noc-reasoning-agent`).

The recipe is not an installed package, so this module reads its files by path from NOC_RECIPE_DIR:
  * prompts/prompt_incident.yaml          system prompt (with the 17 tool schemas) and the user template
  * scripts/utils/reasoning_processes.py  the SOP texts, keyed by fault category
Only these two upstream files are used; nothing in the recipe is modified. The helpers below
(prompt/tool loader, SOP lookup, tool-call and close-code parsers) are what noc_live.py needs.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
from functools import lru_cache
from pathlib import Path

import yaml

RECIPE = Path(os.environ.get("NOC_RECIPE_DIR",
                             Path.home() / "NeMo-Skills/recipes/noc-reasoning-agent")).expanduser()
SOP_FILE = RECIPE / "scripts/utils/reasoning_processes.py"
PROMPT_FILE = RECIPE / "prompts/prompt_incident.yaml"

DEFAULT_SYSTEM = (
    "You are a Network Operations Center (NOC) engineer trying to solve a network incident problem. "
    "Please reason step by step. Use the provided tools to follow the procedure, one step at a time."
)
FALLBACK_SOP = "ran_cell_site_down_recovery"


def check_recipe() -> None:
    """Fail early, with a clear message, if NOC_RECIPE_DIR does not point at the recipe."""
    missing = [p for p in (SOP_FILE, PROMPT_FILE) if not p.is_file()]
    if missing:
        raise FileNotFoundError(
            f"NOC recipe not found under {RECIPE} (missing {', '.join(str(p) for p in missing)}). "
            "Clone https://github.com/NVIDIA/NeMo-Skills and set NOC_RECIPE_DIR to "
            "<clone>/recipes/noc-reasoning-agent.")


@lru_cache(maxsize=1)
def load_sops():
    spec = importlib.util.spec_from_file_location("noc_reasoning_processes", SOP_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.get_reasoning_process_for_fault_category, mod.WORKFLOW_REASONING_PROCESSES


def sop_for(fault_category):
    """(sop_text, sop_key, found). Mirrors the recipe's get_reasoning_process_for_fault_category fallback."""
    get_sop, sops = load_sops()
    fc = str(fault_category or "").strip()
    found = fc in sops
    return get_sop(fault_category), (fc if found else FALLBACK_SOP), found


@lru_cache(maxsize=1)
def load_prompt_and_tools():
    """(user_template, tool_schemas) from the recipe's prompt_incident.yaml."""
    cfg = yaml.safe_load(PROMPT_FILE.read_text())
    tools = []
    for line in cfg["system"].splitlines():
        line = line.strip()
        if line.startswith("{{") and '"type": "function"' in line:
            s = line.replace("{{", "{").replace("}}", "}")
            # The recipe's schemas are each missing one closing brace; repair so they parse.
            s += "}" * max(0, s.count("{") - s.count("}"))
            tools.append(json.loads(s))
    user_tmpl = re.sub(r"\n?<think>\s*\{background\}\s*$", "", cfg["user"])
    return user_tmpl, tools


def fallback_tool_calls(content):
    """Parse Hermes-style <tool_call>{json}</tool_call> if the server's tool-call parser missed it."""
    calls = []
    for i, block in enumerate(re.findall(r"<tool_call>(.*?)</tool_call>", content or "", flags=re.DOTALL)):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        calls.append({"id": f"fallback_{i}", "name": data.get("name"), "arguments": data.get("arguments", {})})
    return calls


def extract_close_code(text):
    m = re.search(r"Close Code:\**\s*\[?([^\]\n]+)", text or "", flags=re.IGNORECASE)
    return m.group(1).strip().strip("*` ").strip() if m else None


def parse_args_json(raw):
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {"_value": val}
    except json.JSONDecodeError:
        return {"_unparsed": raw}
