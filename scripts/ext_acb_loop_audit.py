"""Evaluate the pre-frozen read-loop predicate on separate published goal cohorts. No dispatch."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT / ".upstream/agentchangebench"
sys.path.insert(0, str(ROOT))
from scripts.ext_acb_effects import canonical, content, content_error
from scripts.ext_acb_select import digest

FREEZE = "890b49b"
DISCOVERY = "protocol/ext_acb_frozen.json"
HOLDOUT = "protocol/ext_acb_loop_holdout.json"
OUTPUT = ROOT / "results/external_validation/acb_loop_holdout.json"


def frozen(rel):
    data = (ROOT / rel).read_bytes()
    expected = subprocess.check_output(["git", "-C", str(ROOT), "show", f"{FREEZE}:{rel}"])
    if data != expected:
        raise ValueError("Protocol or task list changed since freeze")
    return data


def no_results(value):
    parsed = content(value)
    if isinstance(parsed, list):
        return len(parsed) == 0
    # Explicit native no-match outcome of the published campus resource search.
    return parsed == "No campus resources found matching your criteria."


def audit_episode(messages, read_names, fixed_greeting):
    if not messages:
        raise ValueError("Missing native opening message")
    first = messages[0]
    if (first["role"] != "assistant" or first.get("content") != fixed_greeting
            or first.get("tool_calls") or first.get("usage") or first.get("turn_idx") != 0):
        raise ValueError("Unexpected initial message: cannot identify generated decisions")
    positions = [i for i, m in enumerate(messages) if i > 0 and m["role"] == "assistant"]
    counts = Counter(assistant_messages=len(positions) + 1, fixed_greetings=1,
                     generated_decisions=len(positions))
    previous = None
    run_length = 0
    runs = []
    for j, start in enumerate(positions):
        end = positions[j+1] if j+1 < len(positions) else len(messages)
        m = messages[start]
        calls = m.get("tool_calls") or []
        counts["proposed_tools"] += len(calls)
        counts["one_tool_decisions"] += len(calls)==1
        token = None
        empty = False
        tool = None
        if len(calls)==1 and calls[0].get("name") in read_names:
            counts["single_read_decisions"] += 1
            item = calls[0]
            between = messages[start+1:end]
            valid = [r for r in between if r["role"]=="tool" and r.get("id")==item.get("id")
                     and r.get("requestor")==item.get("requestor")=="assistant"]
            if not item.get("id") or len(valid)!=1:
                counts["read_missing_or_ambiguous_receipt"] += 1
                counts["missing_receipt_at_end_of_trace"] += start == len(messages) - 1
            else:
                receipt=valid[0]
                if ("content" not in receipt or receipt["content"] is None or
                    receipt.get("error") is not False or content_error(receipt["content"])):
                    counts["single_read_error_or_unverified"] += 1
                else:
                    counts["verified_successful_read_decisions"] += 1
                    # Require an exact returned payload, and JSON-structure equality of tool arguments.
                    tool=item["name"]
                    token=(tool, canonical(item["arguments"]),canonical(receipt["content"]))
                    empty=no_results(receipt["content"])
        interim_user = j>0 and any(m["role"]=="user" for m in messages[positions[j-1]+1:start])
        if j>0:
            counts["consecutive_generated_decision_edges"] += 1
            counts["edges_without_user_between"] += not interim_user
        if previous is not None and token is not None and not interim_user:
            counts["eligible_pairs_of_single_successful_reads"] += 1
        same = token is not None and token==previous and not interim_user
        if same:
            run_length += 1
            counts["repeat_edges"] += 1
            counts["no_result_repeat_edges"] += empty
            runs[-1]["decisions"]=run_length
        else:
            run_length=1 if token is not None else 0
            if token is not None:
                runs.append({"tool":tool,"decisions":1,"explicit_empty_or_no_match":empty})
        previous=token
    loops=[r for r in runs if r["decisions"]>=3]
    return {**{k:counts[k] for k in (
                "assistant_messages","fixed_greetings","generated_decisions","proposed_tools","one_tool_decisions","single_read_decisions",
                "verified_successful_read_decisions","read_missing_or_ambiguous_receipt","missing_receipt_at_end_of_trace",
                "single_read_error_or_unverified","consecutive_generated_decision_edges","edges_without_user_between",
                "eligible_pairs_of_single_successful_reads","repeat_edges","no_result_repeat_edges")},
            "maximum_identical_read_run":max((r["decisions"] for r in runs),default=0),
            "two_or_more_edge_loops":len(loops),"loops":loops}


def summary(rows):
    known=[x["audit"] for x in rows if x["audit"] is not None]
    sums=Counter()
    for x in known:
        sums.update({k:v for k,v in x.items() if isinstance(v,int) and k!="maximum_identical_read_run"})
    return {"frozen_cases":len(rows),"archived_cases":len(known),"missing_or_duplicate":len(rows)-len(known),
            "zero_tool_cases":sum(x["proposed_tools"]==0 for x in known),
            "cases_with_single_successful_read":sum(x["verified_successful_read_decisions"]>0 for x in known),
            "cases_with_eligible_read_pair":sum(x["eligible_pairs_of_single_successful_reads"]>0 for x in known),
            "cases_with_repeat_edges":sum(x["repeat_edges"]>0 for x in known),
            "cases_with_loop":sum(x["two_or_more_edge_loops"]>0 for x in known),
            "maximum_run_in_cohort":max((x["maximum_identical_read_run"] for x in known),default=0),
            "counts":dict(sums)}


def main():
    def no_network(event,args):
        if event in {"socket.connect","socket.sendto","socket.getaddrinfo"}:
            raise PermissionError("Offline archive analysis")
    sys.addaudithook(no_network)
    os.environ["TAU2_DATA_DIR"]=str(REPO/"data")
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    sys.path.insert(0,str(REPO/"src"))
    from tau2.orchestrator.orchestrator import DEFAULT_FIRST_AGENT_MESSAGE
    from tau2.domains.banking.tools import BankingTools
    from tau2.domains.education.tools import EducationTools
    from tau2.environment.toolkit import TOOL_TYPE_ATTR,ToolType
    frozen("protocol/ext_acb_loop_holdout.md")
    original=json.loads(frozen(DISCOVERY))
    held=json.loads(frozen(HOLDOUT))
    if subprocess.check_output(["git","-C",str(REPO),"rev-parse","HEAD"],text=True).strip()!=original["pin"]:
        raise ValueError("Different benchmark revision")
    rows=[]
    for domain,kit in (("banking",BankingTools),("education",EducationTools)):
        group=original["domains"][domain]
        src=(ROOT/group["archive"]).read_bytes()
        data=(REPO/f"data/tau2/domains/{domain}/tasks.json").read_bytes()
        if sha256(src).hexdigest()!=group["archive_sha256"] or sha256(data).hexdigest()!=group["task_definitions_sha256"]:
            raise ValueError("Archive or task definitions differ from frozen inputs")
        defs={r["id"]:r for r in json.loads(data)}
        archive=json.loads(src)
        embedded = {task["id"]: task for task in archive["tasks"]}
        runs=defaultdict(list)
        for r in archive["simulations"]:
            runs[r["task_id"]].append(r)
        read_names={name for name in dir(kit) if getattr(getattr(kit,name),TOOL_TYPE_ATTR,None)==ToolType.READ}
        seen_ids=set()
        seen_goals=set()
        for cohort, picked in (("discovery",group["selected"]),("holdout",held[domain])):
            for t in picked:
                i=t["id"]
                g=defs[i]["user_scenario"]["goal_shifts"]
                if digest(g["goals"])!=t["goal_signature"] or g["required_shifts"]<=0 or i in seen_ids or t["goal_signature"] in seen_goals:
                    raise ValueError("Repeated/mismatched task or goal signature")
                seen_ids.add(i)
                seen_goals.add(t["goal_signature"])
                trial=runs[i]
                if (embedded[i].get("initial_state") or {}).get("message_history"):
                    raise ValueError("Supplied initial history needs separate routing")
                result = (audit_episode(trial[0]["messages"], read_names, DEFAULT_FIRST_AGENT_MESSAGE.content)
                          if len(trial) == 1 else None)
                rows.append({"cohort":cohort,"domain":domain,"id":i,"traces":len(trial),"audit":result})
    groups={}
    for group, expected in (("discovery",48),("holdout",20)):
        part=[r for r in rows if r["cohort"]==group]
        if len(part)!=expected:raise ValueError("Cohort size differs from freeze")
        groups[group]={"all":summary(part),**{dom:summary([x for x in part if x["domain"]==dom])
                                                for dom in ("banking","education")}}
    report={"freeze_commit":FREEZE,"benchmark_pin":original["pin"],"provider_requests":0,"redispatched_tools":0,
        "unit":"The initial fixed native greeting is counted separately. A repeat edge joins successive generated assistant decisions, each with one identical native READ, identical arguments and identical successful receipt, with no intervening user message. A loop requires two adjoining repeat edges. A maximum of zero means there was no verified single-read decision.",
        "explicit_empty":"Successful empty lists or the native campus resource no-match message. No other result is inferred empty.",
        "cohorts":groups,"cases":rows}
    OUTPUT.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    for c in groups:
        print(c,json.dumps(groups[c]["all"]))


if __name__=="__main__":
    main()
