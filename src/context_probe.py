"""Record off-prompt evidence from the pinned local simulator immediately before a decision."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def install(worker, appworld, config):
    import context_integrity
    arm = config["arm"]
    context_integrity.install_receipt_arm(worker, "H1" if arm == "H1" else "H0")
    current = {}
    original_batch = appworld.batch_execute
    original_loop = worker._react_loop

    def batch(world, codes):
        out = original_batch(world, codes)
        current.setdefault("history", []).append([digest(codes), digest(out)])
        return out

    def loop(world, messages, steps, client, *args, **kwargs):
        current.update(world=world, steps=steps)
        if arm == "cap1":
            # AppWorld resets this counter per REPL execution. A_to_B enters
            # the loop after the unmodified native prefix has been replayed.
            world.requester.request_tracker.max_num_requests = 1
        return original_loop(world, messages, steps, client, *args, **kwargs)

    def observe(messages):
        world = current["world"]
        files = sorted(Path(world.output_db_home_path_on_disk).glob("*.jsonl"))
        if {p.stem for p in files} != set(world.task.allowed_apps) | {"admin"}:
            raise ValueError("Incomplete simulator database snapshot")
        steps = current["steps"]
        actions = [s["content"] for s in steps if s["role"] == "assistant"]
        db = {p.stem:sha256(p.read_bytes()).hexdigest() for p in files}
        history = current.get("history", [])
        tracker = world.requester.request_tracker
        check = {"task":world.task.id,"clock":datetime.now().isoformat(),
                 "db":digest(db),"python_io":digest(history),"blocks":len(history),
                 "actions":digest(actions),"n_actions":len(actions),
                 "dispatches":len(tracker.requests),"dispatch_history":digest(tracker.requests)}
        receipt = next((s for s in reversed(steps) if s.get("metadata",{}).get("receipt_at_update")), None)
        if receipt and steps[-1].get("metadata",{}).get("is_intervention") and messages[-2]["content"] != context_integrity.render_receipt(receipt["content"]):
            raise ValueError("Inserted receipt differs from the native output")
        return {"state":check, "receipt_added":bool(receipt and steps[-1].get("metadata",{}).get("is_intervention")),
                "limit":tracker.max_num_requests}

    appworld.batch_execute = batch
    worker._react_loop = loop
    return observe
