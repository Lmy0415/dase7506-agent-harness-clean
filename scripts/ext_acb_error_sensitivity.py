"""Recalculate native TUE on the two registered versions of the same tool results."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/agentchangebench"


def error_string(value):
    try:
        value = json.loads(value)
    except (TypeError, ValueError):
        pass
    return isinstance(value, str) and value.lstrip().startswith("Error:")


def compute():
    def deny_network(event, args):
        if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
            raise RuntimeError("Offline evaluation")

    sys.addaudithook(deny_network)
    from tau2.metrics.tue import extract_tool_calls_for_tue, compute_tue_enhanced

    manifest = json.loads((ROOT/"protocol/ext_acb_frozen.json").read_bytes())
    by_id, pools = [], {}

    def summarize(calls):
        score = compute_tue_enhanced(calls)
        return {key: getattr(score,key) for key in
                ("total_calls","correct_calls","valid_param_calls","overall_tue","tool_correctness","param_accuracy")}

    for domain, cfg in manifest["domains"].items():
        raw = (ROOT/cfg["archive"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == cfg["archive_sha256"]
        archived = json.loads(raw)
        subprocess.run(["git","-C",str(UPSTREAM),"diff","--quiet",archived["info"]["git_commit"],manifest["pin"],
                        "--","src/tau2/metrics/tue.py","src/tau2/metrics/config.py"],check=True)
        sims = {s["task_id"]: s for s in archived["simulations"]}
        for case in cfg["selected"]:
            sim = sims[case["id"]]
            rows = [SimpleNamespace(**{k:v for k,v in m.items() if k not in {"tool_calls","raw_data"}},
                                    tool_calls=[SimpleNamespace(**t) for t in m.get("tool_calls") or []])
                    for m in sim["messages"]]
            before = extract_tool_calls_for_tue(rows)
            changed = 0
            for m in rows:
                if m.role == "tool" and not m.error and error_string(m.content):
                    m.error = True
                    changed += 1
            after = extract_tool_calls_for_tue(rows)
            assert len(before) == len(after)
            by_id.append({"domain":domain,"id":case["id"],"flag_changes":changed,
                          "original":summarize(before),"sensitivity_v1":summarize(after)})
            for cohort in ["all"] + (["strict"] if case["distinct_on_both"] else []):
                for scope in [domain,"both"]:
                    group = pools.setdefault((scope,cohort), {"original":[], "sensitivity_v1":[], "cases":0})
                    group["cases"] += 1
                    group["original"].extend(before)
                    group["sensitivity_v1"].extend(after)
    summaries = {"/".join(k):{name:(rows if name=="cases" else summarize(rows)) for name,rows in v.items()}
                 for k,v in pools.items()}
    out = ROOT/"results/external_validation/acb_error_sensitivity.json"
    out.write_text(json.dumps({"method":"d9d3d05, post hoc v1", "model_requests":0,
                               "cases":by_id, "summaries":summaries},indent=2)+"\n")
    print(json.dumps(summaries["both/all"]))


if __name__ == "__main__":
    if "--child" in sys.argv:
        compute()
    else:
        with TemporaryDirectory() as tmp:
            env={"PATH":os.defpath,"HOME":tmp,"TAU2_DATA_DIR":str(UPSTREAM/"data"),
                 "LITELLM_LOCAL_MODEL_COST_MAP":"True","LOGURU_LEVEL":"CRITICAL","PYTHON_DOTENV_DISABLED":"1","PYTHONNOUSERSITE":"1"}
            subprocess.run([str(ROOT/".upstream/agentchange-venv/bin/python"),__file__,"--child"],env=env,check=True)
