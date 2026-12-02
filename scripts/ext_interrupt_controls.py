"""Synthetic replay/serialization controls for two pinned external benchmark entry points."""

import __future__
import ast
import builtins
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
INTERRUPT = ROOT / ".upstream/interruptbench/Eval"
CHANGE = ROOT / ".upstream/agentchangebench"
OUT = ROOT / "results/external_validation/interrupt_controls.json"
PINS = {
    INTERRUPT / "run.py": "8d8c668efdc240ae2247425d99b49ae9360d29adab3ced9eeb6c038924086429",
    INTERRUPT / "agent/prompts/prompt_constructor.py": "e75d93054b646c239b794f9177f11f14d7540777d3f24f420f68edc70d17c984",
    INTERRUPT / "agent/prompts/jsons/p_webrl_chat_think.json": "d07a0e5c882582b651e877c041a51bb777070ba4eec02391f6ab8d407d12fc0a",
    CHANGE / "src/tau2/agent/llm_agent.py": "5b5b404ae261f4cbaf5769cb7b3cec09a1442f28b5975bb72e4dc857ead03742",
    CHANGE / "src/tau2/utils/llm_utils.py": "20ebca369b6520fc3467d00654fba4f5ffa0c6d4a0f1e5324c88ff31a8dc2697",
}


def reviewed_source(path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PINS[path]:
        raise ValueError(f"Upstream differs from the reviewed source: {path.name}")
    return raw.decode()


def run_node(node, namespace, path):
    # Only selected, reviewed statements from exact content pins enter the interpreter.
    # Fixtures use disjoint markers, no upstream imports, files, provider or real browser.
    module = ast.Module(body=[node], type_ignores=[])
    code = compile(module, str(path.name), "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True)
    exec(code, namespace)


def load_method(path, cls, name, namespace):
    tree = ast.parse(reviewed_source(path))
    scope = tree if cls is None else next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    node = next(n for n in scope.body if isinstance(n, ast.FunctionDef) and n.name == name)
    assert not node.decorator_list
    run_node(node, namespace, path)
    return namespace[name]


def restricted_builtins():
    permitted = ("len", "range", "isinstance", "str", "dict", "Exception", "RuntimeError")
    return {"__builtins__": {name: getattr(builtins, name) for name in permitted}}


class SyntheticPage:
    def __init__(self):
        self.actions = []

    def step(self, action):
        self.actions.append(action["label"])
        marker = page_marker(len(self.actions))
        return {"text": marker}, None, False, None, {"observation_metadata": {}}


def page_marker(step):
    return f"PAGE_STATE_{step}_UNIQUE"


def interrupt_control(mode, k):
    path = INTERRUPT / "run.py"
    runner = ast.parse(reviewed_source(path))
    body = next(x for x in runner.body if isinstance(x, ast.FunctionDef) and x.name == "test")
    replay = next(n for n in ast.walk(body) if isinstance(n, ast.For) and ast.unparse(n.target) == "i" and ast.unparse(n.iter) == "range(k)")
    inject = next(n for n in ast.walk(body) if isinstance(n, ast.If) and ast.unparse(n.test) == "update_intent and (not replay_ended)")
    native_calls = [n for n in ast.walk(body) if isinstance(n, ast.Call) and ast.unparse(n.func) == "agent.next_action"]
    assert len(native_calls) == 1 and [ast.unparse(x) for x in native_calls[0].args] == ["trajectory", "intent"]
    meta = {"action_history": ["None"]}
    initial = {"observation": {"text": page_marker(0)}, "info": {"observation_metadata": {}}}
    env = SyntheticPage()
    ns = restricted_builtins() | {
        "k": k, "requested_k": k, "replay_ended": False, "extra_steps": 0,
        "replay_actions": [{"action_type": "CLICK", "label": f"ACTION_{i}_UNIQUE"} for i in range(1, k + 1)],
        "update_mode": mode, "intent": "INTENT_ORIGINAL", "update_intent": "INTENT_REVISED",
        "state_info": initial, "trajectory": [initial], "meta_data": meta, "env": env,
        "agent": None, "PromptAgent": type("UnusedAgent", (), {}), "ActionTypes": SimpleNamespace(STOP="STOP"),
        "args": SimpleNamespace(action_set_tag="webrl_id"),
        "get_action_description": lambda action, *_a, **_kw: action["label"],
        "_freeze_page_url": lambda info: None, "interrupt_point": {}, "task_spec": {}, "_c": {},
        "replay_file": "synthetic", "logger": SimpleNamespace(info=lambda msg: None),
    }
    run_node(replay, ns, path)
    run_node(inject, ns, path)
    instruction = json.loads(reviewed_source(INTERRUPT / "agent/prompts/jsons/p_webrl_chat_think.json"))
    constructor = load_method(INTERRUPT / "agent/prompts/prompt_constructor.py",
                              instruction["meta_data"]["prompt_constructor"], "construct", restricted_builtins())
    config = SimpleNamespace(provider="bedrock", gen_config={"max_obs_length": 0})
    self = SimpleNamespace(obs_modality="text", instruction=instruction, lm_config=config)
    messages = constructor(self, ns["trajectory"], ns["intent"], meta)
    # Intro examples are independent of our markers. Retain positions relative to archived actions.
    contents = [m["content"] for m in messages]
    flat = "\n".join(contents)
    result = {
        "mode": mode, "k": k, "actions_dispatched": len(env.actions),
        "source_trajectory_state_count": sum("observation" in t for t in ns["trajectory"]),
        "latest_observation_copies": flat.count(page_marker(k)),
        "earlier_observation_copies": [flat.count(page_marker(i)) for i in range(k)],
        "action_text_copies": [flat.count(a) for a in env.actions],
        "original_intent_copies": flat.count("INTENT_ORIGINAL"),
        "revised_intent_copies": flat.count("INTENT_REVISED"),
        "revised_intent_message_index": next(i for i, s in enumerate(contents) if "INTENT_REVISED" in s),
        "latest_observation_message_index": next(i for i, s in enumerate(contents) if page_marker(k) in s),
        "first_prior_action_message_index": next((i for i, s in enumerate(contents) if env.actions and env.actions[0] in s), None),
    }
    assert result["source_trajectory_state_count"] == k + 1
    assert result["latest_observation_copies"] == result["revised_intent_copies"] == 1
    assert result["earlier_observation_copies"] == [0] * k and result["action_text_copies"] == [1] * k
    assert result["original_intent_copies"] == int(mode == "append")
    if k:
        assert result["revised_intent_message_index"] < result["first_prior_action_message_index"] < result["latest_observation_message_index"]
    return result


class User(SimpleNamespace):
    pass


class Assistant(SimpleNamespace):
    def is_tool_call(self):
        return bool(getattr(self, "tool_calls", []))


class Tool(SimpleNamespace):
    pass


class System(SimpleNamespace):
    pass


class Multi(SimpleNamespace):
    pass


def change_control():
    types = {"UserMessage": User, "AssistantMessage": Assistant, "ToolMessage": Tool, "SystemMessage": System}
    convert = load_method(CHANGE / "src/tau2/utils/llm_utils.py", None, "to_litellm_messages", restricted_builtins() | types | {"json": json})
    snapshots = []
    calls = [SimpleNamespace(id=f"synthetic-{s}", name="read_marker", arguments={}) for s in ["a", "b", "c"]]
    replies = iter([Assistant(content=None, tool_calls=calls[1:]), Assistant(content="SYNTHETIC_FOLLOWUP"),
                    Assistant(content="SYNTHETIC_FINAL")])

    def tap(**args):
        snapshots.append(convert(args["messages"]))
        return next(replies)

    method = load_method(CHANGE / "src/tau2/agent/llm_agent.py", "LLMAgent", "generate_next_message",
                         restricted_builtins() | {"generate": tap, "MultiToolMessage": Multi})
    state = SimpleNamespace(system_messages=[System(content="SYNTHETIC_SYSTEM")],
                            messages=[User(content="INTENT_FIRST"), Assistant(content=None, tool_calls=calls[:1])])
    agent = SimpleNamespace(llm="offline", tools=[], llm_args={})
    results = [Tool(content=f"SYNTHETIC_RESULT_{i}", id=c.id) for i, c in enumerate(calls)]
    for message in (results[0], Multi(tool_messages=results[1:]), User(content="INTENT_SECOND")):
        _, state = method(agent, message, state)
    counts = [[sum(m.get("tool_call_id") == c.id for m in snap) for c in calls] for snap in snapshots]
    assert counts == [[1, 0, 0], [1, 1, 1], [1, 1, 1]]
    assert [row["role"] for row in snapshots[-1]] == ["system", "user", "assistant", "tool", "assistant", "tool", "tool", "assistant", "user"]
    assert snapshots[-1][-1]["content"] == "INTENT_SECOND"
    return {"tool_results_each_decision_by_call_id": counts, "revised_user_turn_last": True,
            "final_serialized_roles": [row["role"] for row in snapshots[-1]], "real_archive_outcomes_examined": 0}


if __name__ == "__main__":
    results = {
        "scope": "Synthetic replay and provider-input capture. No full browser, published episode audit, or model calls.",
        "interruptbench": [interrupt_control(mode, k) for mode, k in [("append", 0), ("append", 2), ("replace", 2)]],
        "agentchangebench": change_control(),
        "reviewed_source_sha256": {str(p.relative_to(ROOT / ".upstream")): v for p, v in PINS.items()},
        "provider_requests": 0, "model_cost_usd": 0,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
