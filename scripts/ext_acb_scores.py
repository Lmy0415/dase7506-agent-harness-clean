"""Verify frozen task definitions and published AgentChangeBench rewards, without model calls.

Run using .upstream/agentchange-venv/bin/python scripts/ext_acb_scores.py.
Only public task identifiers, numerical measures, provenance and categorical outcomes are exported.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT / ".upstream/agentchangebench"
MANIFEST = ROOT / "protocol/ext_acb_frozen.json"
OUTPUT = ROOT / "results/external_validation/acb_scores.json"
EFFECTS = ROOT / "results/external_validation/acb_effects.json"
COMPONENTS = ("action", "nl_assertion", "communicate_info")


def read_pinned(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Frozen input changed: {path.name}")
    return json.loads(data)


def git_bytes(ref, name):
    return subprocess.check_output(["git", "-C", str(REPO), "show", f"{ref}:{name}"])


def unique_index(rows, key):
    indexed = {}
    for r in rows:
        if r[key] in indexed:
            raise ValueError("Duplicate task definition")
        indexed[r[key]] = r
    return indexed


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def expanded(task, personas, task_type):
    # Both version-checked domain loaders replace the persona key and then use Task(**data).
    resolved = deepcopy(task)
    user = resolved["user_scenario"]
    if user.get("persona") in personas:
        user["persona"] = personas[user["persona"]]
    return task_type.model_validate(resolved).model_dump(mode="json")


def compare(static, embedded, personas, task_type):
    if static is None or embedded is None:
        return None
    native = expanded(static, personas, task_type)
    return {
        "raw_equal": static == embedded,
        "raw_persona_equal": static["user_scenario"].get("persona") == embedded["user_scenario"].get("persona"),
        "expanded_persona_equal": native["user_scenario"].get("persona") == embedded["user_scenario"].get("persona"),
        "initial_state_equal": native.get("initial_state") == embedded.get("initial_state"),
        "instructions_equal": native["user_scenario"].get("instructions") == embedded["user_scenario"].get("instructions"),
        "goals_and_shift_requirements_equal": native["user_scenario"].get("goal_shifts") == embedded["user_scenario"].get("goal_shifts"),
        "rubric_equal": native.get("evaluation_criteria") == embedded.get("evaluation_criteria"),
        "full_loaded_task_equal": native == embedded,
    }


def score_fields(sim):
    info = sim.get("reward_info") or {}
    detail = (info.get("info") or {}).get("tsr_details") or {}
    weight = detail.get("weights_used") or {}
    observed = (info.get("info") or {}).get("gsrt_v2") or {}
    shifts = observed.get("user_goal_shifts")
    reward = info.get("reward")
    total = detail.get("overall_tsr")
    if not finite(reward):
        reward = None
    arithmetic = None
    if reward is not None and weight and all(k in COMPONENTS and finite(v) and finite(detail.get(k)) for k,v in weight.items()):
        arithmetic = math.isclose(reward, sum(detail[k] * v for k,v in weight.items()), abs_tol=1e-12)
    return {
        "stored_official_reward":reward, "stored_overall_tsr":total if finite(total) else None,
        "stored_reward_equals_tsr":None if reward is None or not finite(total) else math.isclose(reward,total,abs_tol=1e-12),
        "stored_components_reconstruct_reward":arithmetic,
        "weighted_components":{k:detail.get(k) for k in COMPONENTS},
        "stored_weights":{k:weight.get(k) for k in COMPONENTS},
        "termination_reason":sim.get("termination_reason"),
        "stored_db_basis_label":info.get("reward_basis")==["DB"],
        "archived_db_check_present":info.get("db_check") is not None,
        "archived_terminal_business_database_present":any(sim.get(key) is not None for key in
            ("final_state", "final_db", "terminal_state", "ending_state")),
        "archived_goal_shift_records":len(shifts) if isinstance(shifts,list) else None,
        "archived_agent_tool_proposals":sum(len(m.get("tool_calls") or []) for m in sim["messages"] if m["role"]=="assistant"),
    }


def card_scope(case):
    if not case or case.get("status")!="replayed":
        return None
    candidate=[c for c in case["calls"] if c["tool"] in ("lock_card","unlock_card")]
    checked=[c for c in candidate if c.get("strict_through_call") and c.get("card_scope_control")]
    counts={"recorded_card_actions":len(candidate), "return_matched_actions_with_control":len(checked),
            "existing_target_actions":sum(c["card_scope_control"]["target_existed"] for c in checked),
            "actions_with_at_least_one_other_card":sum(c["card_scope_control"]["other_cards_checked"]>0 for c in checked)}
    for name in ("other_cards_checked","other_cards_changed","other_cards_deleted","new_cards","target_changed_outside_status"):
        counts[name]=sum(c["card_scope_control"][name] for c in checked)
    return counts


def summarize(rows):
    select=lambda pred:sum(pred(r) is True for r in rows)
    scored=[r["score"]["stored_official_reward"] for r in rows if r.get("score") and r["score"]["stored_official_reward"] is not None]
    metrics={
        "frozen_tasks":len(rows),"exactly_one_simulation":select(lambda r:r["simulation_count"]==1),
        "embedded_task_present":select(lambda r:r["embedded_task_present"]),
        "stored_reward_count":len(scored),"stored_reward_missing":len(rows)-len(scored),
        "published_reward_mean_scored_only":statistics.mean(scored) if scored else None,
        "published_reward_min":min(scored,default=None),"published_reward_max":max(scored,default=None),
        "published_full_reward":sum(v==1 for v in scored),"published_zero_reward":sum(v==0 for v in scored),
        "termination_reasons":dict(sorted(Counter((r.get("score") or {}).get("termination_reason") or "missing" for r in rows).items())),
        "historical_task_missing":select(lambda r:not r["historical_source_task_present"]),
    }
    for tag in ("pinned_definition","historical_definition"):
        known=[r[tag] for r in rows if r[tag] is not None]
        metrics[tag]={"comparable":len(known),"missing":len(rows)-len(known),
                      "matching_counts":{k:sum(r[k] for r in known) for k in known[0]} if known else {}}
    keys=("stored_reward_equals_tsr","stored_components_reconstruct_reward","stored_db_basis_label","archived_db_check_present",
          "archived_terminal_business_database_present")
    metrics["score_checks"]={k:select(lambda r:(r.get("score") or {}).get(k)) for k in keys}
    metrics["zero_agent_tool_proposal_traces"]=select(lambda r:(r.get("score") or {}).get("archived_agent_tool_proposals")==0)
    metrics["archived_goal_shift_records"]=sum((r.get("score") or {}).get("archived_goal_shift_records") or 0 for r in rows)
    eligible=[r["card_scope_preservation"] for r in rows if r["card_scope_preservation"] is not None]
    counts=Counter()
    for c in eligible:counts.update(c)
    metrics["card_scope_preservation"]={"replay_cases_with_index":len(eligible),
        "cases_with_matched_card_actions":sum(c["return_matched_actions_with_control"]>0 for c in eligible),
        "object_comparisons_count_repeated_opportunities":True,"counts":dict(counts)}
    return metrics


def run():
    def no_network(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise PermissionError("Score verification uses local archives only")

    sys.addaudithook(no_network)
    os.environ["TAU2_DATA_DIR"] = str(REPO / "data")
    sys.path.insert(0,str(REPO / "src"))
    from tau2.data_model.tasks import Task

    manifest=json.loads(MANIFEST.read_bytes())
    if subprocess.check_output(["git","-C",str(REPO),"rev-parse","HEAD"],text=True).strip()!=manifest["pin"]:
        raise ValueError("Unexpected release checkout")
    effects=json.loads(EFFECTS.read_bytes())["cases"]
    rows, source = [], {}
    for domain, group in manifest["domains"].items():
        directory=f"data/tau2/domains/{domain}"
        definitions=unique_index(read_pinned(REPO/directory/"tasks.json",group["task_definitions_sha256"]),"id")
        personas=json.loads(git_bytes(manifest["pin"],directory+"/user_personas.json"))
        archive=read_pinned(ROOT/group["archive"],group["archive_sha256"])
        embedded=unique_index(archive["tasks"],"id")
        runs=defaultdict(list)
        for r in archive["simulations"]:
            runs[r["task_id"]].append(r)
        historical=archive["info"]["git_commit"]
        old=unique_index(json.loads(git_bytes(historical,directory+"/tasks.json")),"id")
        old_personas=json.loads(git_bytes(historical,directory+"/user_personas.json"))
        source[domain]={"archive_declared_commit":historical,
            "archived_commit_static_tasks":len(old),"pinned_static_tasks":len(definitions),
            "same_sources_at_declared_and_pinned_revisions":{p:git_bytes(historical,p)==git_bytes(manifest["pin"],p) for p in
            (f"src/tau2/domains/{domain}/environment.py","src/tau2/data_model/tasks.py","src/tau2/metrics/tsr.py","src/tau2/run.py")}}
        replayed=unique_index(effects[domain],"id")
        for chosen in group["selected"]:
            ident=chosen["id"]
            current=definitions.get(ident)
            embedded_task=embedded.get(ident)
            historical_task=old.get(ident)
            trials=runs.get(ident,[])
            rows.append({"id":ident,"domain":domain,"distinct_on_both":chosen["distinct_on_both"],
                "static_task_present":current is not None,"embedded_task_present":embedded_task is not None,
                "historical_source_task_present":historical_task is not None,
                "historical_raw_matches_static":None if current is None or historical_task is None else historical_task==current,
                "pinned_definition":compare(current,embedded_task,personas,Task),
                "historical_definition":compare(historical_task,embedded_task,old_personas,Task),
                "card_scope_preservation":card_scope(replayed.get(ident)),
                "simulation_count":len(trials),"score":score_fields(trials[0]) if len(trials)==1 else None})
    strict=[r for r in rows if r["distinct_on_both"]]
    if (len(strict),len(rows))!=(37,48):raise ValueError("Frozen denominators changed")
    report={"protocol":"ext_acb_design.md","source_revision":manifest["pin"],"source":source,
      "score_semantics":"Released continuous TSR and termination labels. Arithmetic checks use stored component scores. No judge or provider was invoked.",
      "definition_method":"Domain persona lookup plus released Task schema defaults. No task content or action arguments are exported.",
      "card_scope_method":"Independent scope predicate on matched local native replay. A lock/unlock names one card and is specified to change only its status. Compare complete records of all other pre-existing cards before/after each such call, counting repeated opportunities separately. This does not decide authorization of the chosen target or establish an archived terminal state.",
      "effects_source":"acb_effects.json",
      "all_frozen":summarize(rows),"distinct_on_both":summarize(strict),
      "by_domain":{d:{n:summarize([r for r in sub if r['domain']==d]) for n,sub in [("all_frozen",rows),("distinct_on_both",strict)]} for d in source},
      "rows":rows,"new_provider_requests":0}
    return report


if __name__=="__main__":
    report=run()
    OUTPUT.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    for k in ("distinct_on_both","all_frozen"):
        x=report[k]; print(k,x["frozen_tasks"],x["stored_reward_count"],x["published_reward_mean_scored_only"],x["historical_task_missing"])
