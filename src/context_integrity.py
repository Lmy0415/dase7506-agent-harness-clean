"""InterventionBench vanilla single-update delivery controls, pinned to its public worker."""
from functools import wraps
from hashlib import sha256
from inspect import getsource
from pathlib import Path

WORKER_SHA256 = "f7745f2bec30934647fbc45cc1936242ff7c9cecd3ca72ec931b143c7c22c9cd"
ARMS = ("H0", "H1", "H2", "H3")


def render_receipt(raw):
    """Match the ordinary user-role observation in the released ReAct loop."""
    return "Output:\n```\n" + raw + ("" if raw.endswith("\n") else "\n") + "```\n\n"


def _preserve_last_receipt(official_loop):
    @wraps(official_loop)
    def run(world, messages, steps, client, max_steps, **kwargs):
        due = kwargs.get("inject_after_list")
        if due is not None:
            if due != [0] or kwargs.get("per_step_hook") is not None:
                raise ValueError("Receipt treatment requires one vanilla update at the replay boundary")
            last = steps[-1] if steps else {}
            metadata = last.get("metadata", {})
            if last.get("role") == "assistant" and metadata.get("replay"):
                if metadata["step"] != kwargs["step_offset"]:
                    raise ValueError("Replay ended before the planned update boundary")
                raw = kwargs["initial_obs"]
                if metadata["has_code"]:
                    if not isinstance(raw, str):
                        raise ValueError("Executed replay block has no recorded REPL output")
                    # The final block was executed after the last message was appended.
                    # A no-code block may leave a stale buffer in H0: never forward it.
                    messages.append({"role": "user", "content": render_receipt(raw)})
                    steps.append({"role": "observation", "content": raw, "metadata": {
                        "step": metadata["step"] + 1, "source_action_step": metadata["step"],
                        "receipt_at_update": True,
                    }})
            elif kwargs.get("initial_obs") is not None or kwargs["step_offset"] != 0:
                raise ValueError("Replay provenance does not identify the last action")
        elif kwargs.get("inject_after") is not None:
            raise ValueError("Expected the released single-update run_one replay entry point")
        return official_loop(world, messages, steps, client, max_steps, **kwargs)
    return run


def _clear_stale_replay_output(worker):
    # The replay loop is nested in run_one. Rebuild only the SHA-pinned upstream
    # function, adding the same no-code response its ordinary ReAct path uses.
    # This compiles released runner source. No trajectory text enters the compiler.
    source = getsource(worker.run_one)
    anchor = "                            execution_outputs = [res[0] if res else \"\"]\n"
    if source.count(anchor) != 1:
        raise ValueError("Replay buffer patch no longer applies uniquely")
    changed = source.replace(anchor, anchor + '                        else:\n'
                                          '                            execution_outputs = ["(no code executed)"]\n')
    namespace = {}
    exec(compile(changed, "<pinned InterventionBench run_one + replay no-code fix>", "exec"),
         vars(worker), namespace)
    return namespace["run_one"]


def install_receipt_arm(worker, arm):
    """Install once in a fresh worker, before any boundary observers. H0 is upstream."""
    if arm not in ARMS:
        raise ValueError("Unknown receipt comparison arm")
    if sha256(Path(worker.__file__).read_bytes()).hexdigest() != WORKER_SHA256:
        raise ValueError("Unexpected InterventionBench AppWorld worker source")
    previous = getattr(worker, "_receipt_arm", None)
    if previous == arm:
        return
    if previous is not None:
        raise ValueError("Each receipt arm needs a fresh worker")
    if arm in ("H2", "H3"):
        worker.run_one = _clear_stale_replay_output(worker)
    if arm in ("H1", "H3"):
        worker._react_loop = _preserve_last_receipt(worker._react_loop)
    worker._receipt_arm = arm
