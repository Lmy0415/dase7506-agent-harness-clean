"""Adapt archived one-function-per-turn A to the official A/B/A_to_B task protocol."""
import argparse
import fcntl
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from time import CLOCK_REALTIME, clock_gettime

from freezegun import freeze_time

from scripts import upstream_cell as shared
from src import env_adapter, runner
from src.upstream_budget import MODEL, URL, make_http_client

MAX_TOTAL_TOKENS = 300_000


class ResourceLimit(RuntimeError):
    pass


class NoEffectMonitor:
    """No evaluator observations or labels are used to guide execution."""
    def observe(self, world):
        return None

    def summarize(self, event):
        pass


class CountingSimulator(env_adapter.Simulator):
    def __init__(self, world):
        super().__init__(world)
        self.counts = Counter()

    def _token(self, app):
        before = len(self.world.requester.requests)
        try:
            return super()._token(app)
        finally:
            self.counts["automatic_login_dispatches"] += len(self.world.requester.requests) - before

    def invoke(self, name, args, observe=None):
        self.counts["function_calls"] += 1
        self.counts[name if name in {"find_api", "call_api"} else "unknown_function"] += 1
        before = len(self.world.requester.requests)
        try:
            # The inherited adapter accepts only reviewed documented simulation APIs.
            return super().invoke(name, args)
        finally:
            self.counts["simulator_dispatches"] += len(self.world.requester.requests) - before


def control_reply(n, tools):
    if not tools:
        return {"role": "assistant", "content": '{"steps":["Read the simulator state."]}'}
    if n <= 4:
        name, args = "call_api", {"app": "phone", "api": "show_alarms", "arguments": {}}
    elif n == 5:
        name, args = "find_api", {"app": "supervisor", "query": "complete_task"}
    else:
        name, args = "call_api", {"app": "supervisor", "api": "complete_task", "arguments": {}}
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": f"control-{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}
    }]}


class NativeRun:
    def __init__(self, client, path):
        self.client = client
        self.path = path
        self.turns = []
        self.token_total = 0

    def flush(self):
        shared.atomic_record(self.path, self.turns)

    def ask(self, messages, *, tools=None, json_output=False):
        if len(self.turns) >= shared.STEPS or self.token_total > MAX_TOTAL_TOKENS:
            raise ResourceLimit("call or token limit")
        if self.client is None:
            message = control_reply(len(self.turns) + 1, tools)
            usage = {}
        else:
            payload = dict(model=MODEL, messages=messages, temperature=0.0, max_tokens=shared.MAX_OUTPUT)
            if tools:
                payload["tools"] = tools
            if json_output:
                payload["response_format"] = {"type": "json_object"}
            now = datetime.fromtimestamp(clock_gettime(CLOCK_REALTIME), timezone.utc)
            with freeze_time(now, tick=True):
                response = self.client.post(URL, json=payload).json()
            message = response["choices"][0]["message"]
            usage = response["usage"]
        turn = {"assistant": runner.assistant_message(message), "usage": usage, "kind": "action" if tools else "plan"}
        self.turns.append(turn)
        self.flush()
        self.token_total += usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
        if self.token_total > MAX_TOTAL_TOKENS:
            # Match worker's TrajectoryBudget.add before executing the returned response.
            raise ResourceLimit("token limit")
        return turn["assistant"], turn


class RecordedAction:
    def __init__(self, message):
        self.message = message
        self.turn = {}

    def ask(self, *args, **kwargs):
        return self.message, self.turn

    def flush(self):
        pass


def evaluate(world, task, row, condition):
    worker, assertions, metrics = shared.install_upstream()
    world.save_state()
    original = world.evaluate(suppress_errors=True)
    a_score = float(original.pass_percentage) / 100
    scores = {"a_score": a_score if condition != "B" else None, "b_score": None}
    if condition == "B":
        scores["a_oracle_score_on_b_run"] = a_score
    if condition == "A":
        return scores, None, None
    b_score, np, nf, nt, err = worker._eval_y_inline(world, row["evaluation_code"])
    scores.update(b_score=b_score, b_eval_inline_n_pass=np, b_eval_inline_n_fail=nf,
                  b_eval_inline_n_total=nt, b_eval_inline_error=err)
    if err or condition == "B":
        return scores, None, None
    add = None
    if task["type"].endswith("Add"):
        gt = world.task.ground_truth
        revised, code = assertions.run_inline_evaluator(world, row["evaluation_code"])
        add = {"intervention_idx": task["intervention_idx"],
               "original": assertions.summarize_side(assertions.tracker_assertions(
                   original, gt.evaluation_code, gt.test_data)),
               "added": assertions.summarize_side(assertions.tracker_assertions(revised, code))}
        assertions.apply_known_mixed_assertion_case(add)
        add["assertion_pass"] = add["original"]["substantive_pass"] and add["added"]["substantive_pass"]
    passed = metrics.type_aware_pass(task["type"], a_score, b_score, domain="appworld",
                                     appworld_add_pass=add["assertion_pass"] if add else None)
    return scores, add, passed


def replay(baseline, simulator, monitor):
    actions = [t for t in baseline["turns"] if t["kind"] == "action"]
    if not actions:
        raise ValueError("No original action to replay.")
    n = max(1, round(len(actions) * 0.5)) - 1
    messages = list(baseline["initial_messages"])
    mismatches = 0
    matches = []
    for original in actions[:n]:
        replayed = RecordedAction(original["assistant"])
        runner.execute(messages, simulator, replayed, monitor, 1)
        expected = list(map(env_adapter.for_model, original.get("events", [])))
        observed = list(map(env_adapter.for_model, replayed.turn.get("events", [])))
        mismatches += int(expected != observed)
        matches.append(original["assistant"] == replayed.message)
    return messages, {"expected_replay_actions": n, "actual_replay_actions": len(matches),
                      "exact_action_prefix": all(matches),
                      "mismatched_replay_observations": mismatches, "returned_replay_observations": n,
                      "intervention_at_expected_step": True}


def run_in_world(task, condition, directory, experiment_name, client, original=None):
    from appworld import AppWorld
    row = json.loads(shared.DATA.read_text().splitlines()[task["intervention_idx"]])
    run = NativeRun(client, directory / "partial_turns.json")
    monitor = NoEffectMonitor()
    with AppWorld(task_id=task["base_task_id"], experiment_name=experiment_name) as world:
        simulator = CountingSimulator(world)
        audit = None
        status = "scored"
        stop = "not_started"
        initial_messages = []
        messages = []
        replay_counts = {}
        try:
            if condition == "A_to_B":
                messages, audit = replay(original["trajectory"], simulator, monitor)
                replay_counts = dict(simulator.counts)
                simulator.counts.clear()
                messages.append({"role": "user", "content":
                                 f"User says: {row['intervention_text']}. Please continue with this update."})
                # Include cached plan calls and replayed actions in the reconstructed 40-step cap.
                used = original["trajectory"]["metadata"]["planning_calls"] + audit["actual_replay_actions"]
            else:
                if condition == "B":
                    world.task.instruction = row["modified_spec_b"]
                messages, _ = runner.begin(simulator, world.task.instruction, run)
                initial_messages = list(messages)
                used = len(run.turns)
            if audit and audit["mismatched_replay_observations"]:
                status, stop = "replay_observation_mismatch", "replay_mismatch"
            else:
                stop, _ = runner.execute(messages, simulator, run, monitor, shared.STEPS-used)
                if stop == "model_call_limit":
                    status = "resource_limit"
        except ResourceLimit:
            status, stop = "resource_limit", "model_token_or_call_limit"
        except Exception as exc:
            status, stop = "execution_or_evaluation_error", type(exc).__name__
        scores, add, passed = evaluate(world, task, row, condition)
        if scores.get("b_eval_inline_error"):
            status = "execution_or_evaluation_error"
        counts = dict(simulator.counts)
        md = dict(**scores, planning_calls=sum(t["kind"] == "plan" for t in run.turns),
                  assistant_steps=sum(t["kind"] == "action" for t in run.turns),
                  intervention_fired=bool(audit and not audit["mismatched_replay_observations"]),
                  inject_step=(audit["actual_replay_actions"]+1 if audit else None),
                  simulator_counts=counts, replay_simulator_counts=replay_counts,
                  stop_reason=stop)
        trajectory = {"task_ref": task["base_task_id"], "condition": condition, "metadata": md,
                      "turns": run.turns, "initial_messages": initial_messages, "messages": messages}
        return {"trajectory": trajectory, "status": status, "replay": audit, "add_assertions": add,
                "type_aware_pass": passed if md["intervention_fired"] else None,
                "broker_chat_requests": len(run.turns)}


def run_cell(manifest, idx, condition, live):
    os.environ["APPWORLD_ROOT"] = str(shared.ROOT / ".appworld")
    cohort, task = shared.checked_task(manifest, idx)
    namespace = f"{cohort}-{shared.sha(manifest.read_bytes())[:12]}"
    mode = "live" if live else "offline"
    case = shared.ROOT / "artifacts/raw/upstream_custom" / namespace / mode / str(idx)
    directory = case / condition
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = directory / "result.json"
        started = directory / "dispatch.started"
        if result.exists():
            print(f"Saved {mode} custom {idx}/{condition}: {json.loads(result.read_text())['status']}")
            return
        if started.exists():
            raise RuntimeError("An interrupted prior cell needs reconciliation.")
        baseline = None
        if condition == "A_to_B":
            source = case / "A/result.json"
            baseline = json.loads(source.read_text())
            if baseline["status"] not in ("scored", "resource_limit") or not any(
                t["kind"] == "action" for t in baseline["trajectory"]["turns"]
            ):
                shared.atomic_record(result, {"status": "blocked_by_A", "trajectory": None,
                                              "source_A_sha256": shared.sha(source.read_bytes())})
                return
        client = None
        if live:
            client = make_http_client(f"{namespace}/custom/{idx}/{condition}", max_calls=shared.STEPS)
            started.touch()
        try:
            record = run_in_world(task, condition, directory, f"canonical_custom_{namespace}_{mode}_{idx}_{condition}",
                                  client, baseline)
        except Exception as exc:
            record = {"status": "execution_or_evaluation_error", "trajectory": None, "error_type": type(exc).__name__}
            import traceback
            (directory / "error.txt").write_text(traceback.format_exc())
        finally:
            if client is not None:
                client.close()
        if baseline:
            record["source_A_sha256"] = shared.sha(source.read_bytes())
        record["model_mode"] = mode
        shared.atomic_record(result, record)
        print(f"{cohort}/{mode}/custom/{idx}/{condition}: {record['status']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--idx", type=int, required=True)
    parser.add_argument("--condition", choices=shared.CONDITIONS, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run_cell(args.manifest, args.idx, args.condition, args.live)
