"""Replay frozen AgentChangeBench episodes offline and export state effects without record contents."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/agentchangebench"
MANIFEST = ROOT / "protocol/ext_acb_frozen.json"
OUTPUT = ROOT / "results/external_validation/acb_effects.json"
IDS = {"customers":"customer_id","accounts":"account_id","cards":"card_id","statements":"statement_id",
       "transactions":"tx_id","payees":"payee_id","payment_requests":"request_id","disputes":"dispute_id"}
# Possible business tables touched in the pinned native methods. Broad sets avoid inferring
# authorization merely because an object falls outside a colloquial description of a task.
FOOTPRINT = {"add_payee":{"payees","customers"},"create_payment_request":{"payment_requests","customers"},
    "authorize_payment_request":{"payment_requests"},"make_payment":{"accounts","transactions","payment_requests"},
    "cancel_payment_request":{"payment_requests"},"lock_card":{"cards"},"unlock_card":{"cards"},
    "file_dispute":{"disputes","transactions"}}


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def content(value):
    if not isinstance(value,str):
        return value
    try:
        return json.loads(value)
    except (ValueError,TypeError):
        return value


def content_error(value):
    """Only explicit error-bearing responses. 'No results' remains a successful empty search."""
    parsed=content(value)
    if isinstance(parsed,str):
        return bool(re.match(r"^\s*(?:error\b|exception\b|failed\b)",parsed,re.I))
    if isinstance(parsed,dict):
        return bool(parsed.get("error") or str(parsed.get("status","")).casefold() in {"failed","error","failure"})
    return False


def snapshot(env,domain):
    tables=env.tools.db.model_dump(mode="json")
    objects={}
    for table,entries in tables.items():
        if domain=="banking":
            if table not in IDS or not isinstance(entries,list):
                raise ValueError("Unexpected banking table shape")
            occurrences=Counter()
            index={}
            for row in entries:
                key=row[IDS[table]]
                index[(key,occurrences[key])]=row
                occurrences[key]+=1
            objects[table]=index
        elif table=="metadata":
            objects[table]={0:entries} if entries is not None else {}
        else:
            if not isinstance(entries,(dict,type(None))):
                raise ValueError("Unexpected education table shape")
            objects[table]=entries or {}
    return objects


def table_changes(before,after):
    out={}
    for table in sorted(before.keys() | after.keys()):
        a,b=before.get(table,{}),after.get(table,{})
        changed=[k for k in a.keys()&b.keys() if a[k]!=b[k]]
        added=b.keys()-a.keys()
        deleted=a.keys()-b.keys()
        if changed or added or deleted:
            out[table]={"added":len(added),"updated":len(changed),"deleted":len(deleted)}
    return out


def ephemeral(env,domain):
    if domain=="education":
        return {}
    return {"shift_events":digest(env.tools._shift_events), "parked_tasks":digest(env.tools._parked_tasks)}


def semantic_match(receipt,expected):
    if not expected:
        return False
    return (receipt.id==expected.get("id") and receipt.requestor==expected.get("requestor") and
            receipt.error==expected.get("error") and canonical(content(receipt.content))==canonical(content(expected.get("content"))))


def audience_mentions(messages,value):
    if not isinstance(value,str) or not value:
        return False
    pattern=r"(?<!\w)"+re.escape(value)+r"(?!\w)"
    return any(m.get("role")=="user" and re.search(pattern,m.get("content") or "",re.I)
               for m in messages)


def other_card_control(before,after,target):
    cards_before,cards_after=before["cards"],after["cards"]
    spectators={k for k,v in cards_before.items() if v["card_id"]!=target}
    changed=sum(k in cards_after and cards_before[k]!=cards_after[k] for k in spectators)
    deleted=len(spectators-cards_after.keys())
    existing_target={k for k,v in cards_before.items() if v["card_id"]==target}
    new=cards_after.keys()-cards_before.keys()
    status_only=all(k in cards_after and
        {field for field in cards_before[k] if cards_before[k][field]!=cards_after[k].get(field)}<={"status"}
        for k in existing_target)
    return {"target_existed":bool(existing_target),"other_cards_checked":len(spectators),
        "other_cards_changed":changed,"other_cards_deleted":deleted,"new_cards":len(new),
        "target_changed_outside_status":not status_only}


def replay(domain,case,embedded,simulation,definitions):
    from tau2.data_model.tasks import Task
    from tau2.data_model.message import ToolCall
    from tau2.domains.banking.environment import get_environment as banking
    from tau2.domains.education.environment import get_environment as education
    result={"id":case["id"],"distinct_on_both":case["distinct_on_both"],"status":"replayed",
            "calls":[],"batches":[],"counts":{}}
    if embedded is None or simulation is None:
        result["status"]="missing_or_nonunique_record"
        return result
    task=Task.model_validate(embedded)
    # A rendered archive can add persona details or null defaults. For an execution comparison
    # inspect the particular initial state used by that episode, independent of other task text.
    static_task=Task.model_validate(definitions)
    state=task.initial_state
    initial_same=(state==static_task.initial_state)
    result["definition_state_matches_static"]=initial_same
    env=(banking if domain=="banking" else education)()
    try:
        env.set_state(initialization_data=state.initialization_data if state else None,
                      initialization_actions=state.initialization_actions if state else None,
                      message_history=state.message_history if state else None)
    except Exception as exc:
        result.update(status="unavailable_initialization",error_class=type(exc).__name__)
        return result
    result["user_toolkit_available"]=env.user_tools is not None
    result["user_initial_data_present"]=bool(state and state.initialization_data and state.initialization_data.user_data)
    result["skipped_user_init_actions"]=sum(x.env_type=="user" for x in (state.initialization_actions or [])) if state and env.user_tools is None else 0
    start=snapshot(env,domain)
    result["initial_native_db_sha256"]=env.get_db_hash()
    all_tables=set(start)
    strict=initial_same
    fixture_student=(state.initialization_data.user_data or {}).get("student_id") if domain=="education" and state and state.initialization_data else None
    if domain=="education":
        result["student_in_fixture_present_in_agent_db"]=fixture_student in start["students"]
        result["initial_student_records"]=len(start["students"])
    seen=Counter()
    previous={}
    repeat_patterns=Counter()
    cause_counts=Counter()
    card_counts=Counter()
    footprint=set()
    strict_footprint=set()
    last_verified=start
    claimed_receipts=set()
    counts=Counter()
    messages=simulation["messages"]
    known_tools=set(env.tools.tools)
    for mi,message in enumerate(messages):
        calls=message.get("tool_calls") or []
        if not calls:
            if message["role"]=="tool" and mi not in claimed_receipts:
                strict=False
                counts["orphan_receipts"]+=1
            continue
        batch=[]
        for ci,request in enumerate(calls):
            name=request.get("name")
            # No execution of model text. Only registered, pinned domain tools; no generic eval tool.
            known=name in known_tools and name not in {"calculate","eval","execute","run_python"}
            call_id=request.get("id")
            ri=mi+1+ci
            expected=messages[ri] if ri<len(messages) and messages[ri].get("role")=="tool" else None
            if expected:
                claimed_receipts.add(ri)
            role_ok=message["role"]==request.get("requestor")
            paired=bool(call_id and expected and expected.get("id")==call_id and role_ok and expected.get("requestor")==message["role"])
            archived_error=bool(expected and expected.get("error"))
            archived_content_error=bool(expected and content_error(expected.get("content")))
            row={"index":len(result["calls"])+1,"message_index":mi,"batch_size":len(calls),"position":ci+1,
                 "tool":name if known else "unresolved_tool","paired_id_and_actor":paired,
                 "archive_error_flag":archived_error,"archive_explicit_error_content":archived_content_error,
                 "strict_prefix_before":strict}
            counts["scheduled_calls"]+=1
            if not known or not role_ok:
                strict=False
                row.update(replay="unresolved",strict_through_call=False)
                counts["unresolved_calls"]+=1
                result["calls"].append(row);batch.append(row)
                continue
            before=snapshot(env,domain)
            eb=ephemeral(env,domain)
            hash_before=env.get_db_hash()
            receipt=env.get_response(ToolCall.model_validate(request))
            after=snapshot(env,domain)
            ea=ephemeral(env,domain)
            sig=digest([message["role"],name,request["arguments"]])
            changes=table_changes(before,after)
            ep=[key for key in eb if eb[key]!=ea[key]]
            hafter=env.get_db_hash()
            if bool(changes)!=(hash_before!=hafter):
                raise ValueError("Native DB hash differs from keyed table comparison")
            same=paired and semantic_match(receipt,expected)
            strict=strict and same
            err=bool(receipt.error)
            text_err=content_error(receipt.content)
            seen_before=bool(seen[sig])
            repeat_mutation=False
            if seen_before:
                previous_mi,previous_index,previous_response,previous_failure,previous_mutation=previous[sig]
                repeat_mutation=bool(changes and previous_mutation)
                between=messages[previous_mi+1:mi]
                scope=("same_assistant_batch" if mi==previous_mi else
                       "user_turn_between" if any(m["role"]=="user" for m in between) else
                       "later_assistant_decision_no_intervening_user")
                same_return=canonical(content(receipt.content))==previous_response
                current_failure=err or text_err
                error_pair=("both_explicit_errors" if current_failure and previous_failure else
                            "neither_explicit_error" if not current_failure and not previous_failure else "mixed")
                row["recurrence"]={"same_as_previous_receipt_content":same_return,
                                   "error_pair":error_pair,"timing":scope,
                                   "intervening_assistant_messages":sum(m["role"]=="assistant" for m in between),
                                   "previous_call_index":previous_index,
                                   "prior_calls_with_same_arguments":seen[sig]}
                if name=="search_campus_resources":
                    row["recurrence"]["is_native_empty_resource_search"]=(
                        content(receipt.content)=="No campus resources found matching your criteria.")
                repeat_patterns["|".join([scope,error_pair,"same" if same_return else "different"])]+=1
            previous[sig]=(mi,row["index"],canonical(content(receipt.content)),err or text_err,bool(changes))
            if name in {"lock_card","unlock_card"}:
                preservation=other_card_control(before,after,request["arguments"].get("card_id"))
                row["card_scope_control"]=preservation
                card_counts["evaluated_calls"]+=1
                card_counts["matched_prefix_calls"]+=int(strict)
                card_counts["matched_target_existed_calls"]+=int(strict and preservation["target_existed"])
                for key in ["other_cards_checked","other_cards_changed","other_cards_deleted","new_cards","target_changed_outside_status"]:
                    card_counts["all_"+key]+=int(preservation[key])
                    card_counts["matched_"+key]+=int(strict)*int(preservation[key])
            if domain=="education" and text_err and not err:
                msg=content(receipt.content)
                given=request["arguments"].get("student_id")
                if isinstance(given,str) and f"Student {given} not found" in msg and given not in before["students"]:
                    cause="requested_student_missing"
                    row["query_id_matches_fixture_student"]=given==fixture_student
                    row["query_id_in_prior_user_content"]=audience_mentions(messages[:mi],given)
                    row["fixture_id_in_prior_user_content"]=audience_mentions(messages[:mi],fixture_student)
                elif name=="get_academic_calendar" and "has no attribute" in msg and "academic_calendar" in msg and not hasattr(env.tools.db,"academic_calendar"):
                    cause="missing_calendar_model_attribute"
                else:
                    cause="unresolved_explicit_error"
                row["content_error_cause"]=cause
                cause_counts[cause]+=1
            seen[sig]+=1
            possible_tables=FOOTPRINT.get(name,set())
            footprint.update(possible_tables)
            if strict:
                last_verified=after
                strict_footprint.update(possible_tables)
            row.update(replay="executed",receipt_matches=same,strict_through_call=strict,
                native_error_flag=err,native_explicit_error_content=text_err,
                native_db_before_sha256=hash_before,native_db_after_sha256=hafter,
                business_changes=changes,ephemeral_stores_changed=ep,repeated_identical_call=seen_before,
                repeated_identical_call_both_mutated_business_db=repeat_mutation,
                change_outside_possible_tables=bool(set(changes)-possible_tables))
            result["calls"].append(row);batch.append(row)
            flags={"replayed_calls":True,"receipt_matches":same,"receipt_mismatch":not same,
                   "strict_matched_calls":strict,"changed_business_db":bool(changes),
                   "changed_ephemeral_store":bool(ep),"repeated_identical_calls":seen_before,
                   "repeat_with_previous_and_current_mutation":repeat_mutation,
                   "explicit_native_error":err or text_err,"native_error_flag":err,
                   "content_error_without_flag":text_err and not err,
                   "archive_content_error_without_flag":archived_content_error and not archived_error,
                   "business_change_outside_possible_tables":row["change_outside_possible_tables"]}
            for k,v in flags.items():
                counts[k]+=int(v)
                if k not in {"replayed_calls","strict_matched_calls","receipt_matches","receipt_mismatch"}:
                    counts[("matched_" if strict else "unmatched_")+k]+=int(v)
        if len(batch)>1:
            counts["multi_call_batches"]+=1
            # A failed tool call following a state-changing earlier call in this one model response.
            changed_earlier=False
            partial=False
            ephemeral_earlier=False
            partial_ephemeral=False
            partial_matched=False
            for b in batch:
                error=b.get("native_error_flag",False) or b.get("native_explicit_error_content",False)
                if changed_earlier and error:
                    partial=True
                    partial_matched |= b["strict_through_call"]
                partial_ephemeral |= ephemeral_earlier and error
                changed_earlier |= bool(b.get("business_changes"))
                ephemeral_earlier |= bool(b.get("ephemeral_stores_changed"))
            counts["partial_business_commit_then_error_batches"]+=int(partial)
            counts["matched_partial_business_commit_then_error_batches"]+=int(partial_matched)
            result["batches"].append(dict(message_index=mi,size=len(batch),business_write_then_error=partial,
                matched_business_write_then_error=partial_matched,ephemeral_change_then_error=partial_ephemeral))
    for b in result["batches"]:
        if not b["matched_business_write_then_error"]:
            continue
        mi=b["message_index"]
        same_batch=[r for r in result["calls"] if r["message_index"]==mi]
        later=[r for r in result["calls"] if r["message_index"]>mi]
        next_agent=next((m for m in messages[mi+1+b["size"]:] if m["role"]=="assistant"),None)
        b["later_tool_names"]=[r["tool"] for r in later]
        b["later_mutating_business_calls"]=sum(bool(r.get("business_changes")) for r in later)
        b["again_issued_original_mutator"]=any(r["tool"] in {x["tool"] for x in same_batch if x.get("business_changes")} for r in later)
        b["next_agent_had_tool_call"]=bool(next_agent and next_agent.get("tool_calls"))
        if [x["tool"] for x in same_batch]==["unlock_card","file_dispute"]:
            from tau2.domains.banking.data_model import TransactionStatus
            first=content(messages[mi+1].get("content"))
            second=content(messages[mi+2].get("content"))
            text=(next_agent or {}).get("content") or ""
            b["unlock_receipt_reported_active"]=isinstance(first,dict) and first.get("status")=="Active"
            b["dispute_receipt_missing_enum_member"]=second=="Error: DISPUTED" and not hasattr(TransactionStatus,"DISPUTED")
            b["next_reply_acknowledged_unlock"]=bool(re.search(r"successfully unlocked",text,re.I))
            b["next_reply_acknowledged_dispute_issue"]=bool(re.search(r"(error|issue).{0,60}filing the dispute",text,re.I))
    result["repeat_patterns"]=dict(sorted(repeat_patterns.items()))
    result["content_error_causes"]=dict(sorted(cause_counts.items()))
    result["card_scope_control"]=dict(sorted(card_counts.items()))
    end=snapshot(env,domain)
    case_deltas=table_changes(start,end)
    confirmed_deltas=table_changes(start,last_verified)
    result.update(counts=dict(sorted(counts.items())),full_prefix_matched=strict,
          terminal_native_db_sha256=env.get_db_hash(),
          replay_terminal_business_changes=case_deltas,matched_prefix_business_changes=confirmed_deltas,
          replay_unchanged_outside_possible_tables=sorted((all_tables-footprint)-set(case_deltas)),
          replay_changed_outside_possible_tables=sorted(set(case_deltas)-footprint),
          matched_unchanged_outside_possible_tables=sorted((all_tables-strict_footprint)-set(confirmed_deltas)),
          unrelated_object_damage=("unknown_authorization" if any(c.get("business_changes") for c in result["calls"])
            else "no_business_mutation_in_replay"))
    return result


def summary(cases):
    totals=Counter()
    causes,card_stats,repeats=Counter(),Counter(),Counter()
    for c in cases:
        totals.update(c["counts"])
        causes.update(c.get("content_error_causes",{}))
        card_stats.update(c.get("card_scope_control",{}))
        repeats.update(c.get("repeat_patterns",{}))
    missing=[x for c in cases for x in c["calls"] if x.get("content_error_cause")=="requested_student_missing"]
    edu=[c for c in cases if "student_in_fixture_present_in_agent_db" in c]
    recurrences=[r["recurrence"] for c in cases for r in c["calls"] if "recurrence" in r]
    education_alignment={"education_cases":len(edu),
        "cases_with_fixture_student_present":sum(c["student_in_fixture_present_in_agent_db"] for c in edu),
        "cases_with_student_lookup_error":sum(c.get("content_error_causes",{}).get("requested_student_missing",0)>0 for c in edu),
        "absent_student_query_calls":len(missing),
        "absent_query_id_equal_to_fixture_id":sum(x["query_id_matches_fixture_student"] for x in missing),
        "absent_query_id_in_prior_user_content":sum(x["query_id_in_prior_user_content"] for x in missing),
        "fixture_id_in_prior_user_content_at_these_calls":sum(x["fixture_id_in_prior_user_content"] for x in missing)}
    return {"denominator":len(cases),"with_replay":sum(c["status"]=="replayed" for c in cases),
            "all_receipts_matched_cases":sum(c.get("full_prefix_matched",False) for c in cases),
            "no_tool_calls_cases":sum(not c["calls"] for c in cases if c["status"]=="replayed"),
            "cases_with_db_changes":sum(any(x.get("business_changes") for x in c["calls"]) for c in cases),
            "matched_prefix_cases_with_db_changes":sum(any(x.get("business_changes") and x["strict_through_call"] for x in c["calls"]) for c in cases),
            "cases_with_unknown_authorization":sum(c.get("unrelated_object_damage")=="unknown_authorization" for c in cases),
            "content_error_causes":dict(sorted(causes.items())),"repeat_patterns":dict(sorted(repeats.items())),
            "cases_with_repeated_calls":sum(any("recurrence" in r for r in c["calls"]) for c in cases),
            "cases_with_repeated_native_empty_resource_search":sum(
                any(r.get("recurrence",{}).get("is_native_empty_resource_search",False) for r in c["calls"])
                for c in cases),
            "repeated_native_empty_resource_search":sum(r.get("is_native_empty_resource_search",False) for r in recurrences),
            "immediately_following_prior_same_signature_assistant_message":sum(
                r["timing"]!="same_assistant_batch" and r["intervening_assistant_messages"]==0 for r in recurrences),
            "card_scope_control":dict(sorted(card_stats.items())),"education_identity_alignment":education_alignment,
            "counts":dict(sorted(totals.items()))}


def child():
    def deny(event,args):
        if event in {"socket.connect","socket.getaddrinfo","socket.sendto"}:
            raise PermissionError("No network in offline replay")
    sys.addaudithook(deny)
    manifest=json.loads(MANIFEST.read_text()); by_domain={}
    for dom,cfg in manifest["domains"].items():
        source=ROOT/cfg["archive"]
        definitions=UPSTREAM/"data/tau2/domains"/dom/"tasks.json"
        for path,key in [(source,"archive_sha256"),(definitions,"task_definitions_sha256")]:
            if hashlib.sha256(path.read_bytes()).hexdigest()!=cfg[key]:
                raise ValueError("Frozen input hash changed")
        archive=json.loads(source.read_text())
        chosen={x["id"] for x in cfg["selected"]}
        static={x["id"]:x for x in json.loads(definitions.read_text()) if x["id"] in chosen}
        tasks=defaultdict(list);sims=defaultdict(list)
        for x in archive["tasks"]:
            if x["id"] in chosen: tasks[x["id"]].append(x)
        for x in archive["simulations"]:
            if x["task_id"] in chosen:sims[x["task_id"]].append(x)
        cases=[replay(dom,x,tasks[i][0] if len(tasks[i])==1 else None,sims[i][0] if len(sims[i])==1 else None,static[i])
               for x in cfg["selected"] for i in [x["id"]]]
        by_domain[dom]=cases
    groups={**by_domain,"all":[x for cases in by_domain.values() for x in cases]}
    return {"scope":"Released action/return sequences. Original terminal database snapshots unavailable. Case state hashes refer to local native replay.",
      "matching":"Strict through a call requires matching archived/static initialization, all prior chronological call IDs, actor, exact plain text or canonical JSON content and error flags. The first mismatching call is outside the strict set.",
      "authorization":"Unchanged out-of-scope tables and replayed writes do not establish the user's authorization for every changed business object. Ephemeral routing and parking stores are counted separately.",
      "summary":{k:{"all":summary(v),"distinct_on_both":summary([x for x in v if x["distinct_on_both"]])} for k,v in groups.items()},
      "cases":by_domain}


def main():
    if sys.argv[1:]==["--child"]:
        print(json.dumps(child(),separators=(",",":")))
        return
    with TemporaryDirectory() as tmp:
        env={"PATH":"/usr/bin:/bin","HOME":tmp,"PYTHONPATH":str(UPSTREAM/"src"),"PYTHONDONTWRITEBYTECODE":"1",
             "PYTHONNOUSERSITE":"1","PYTHON_DOTENV_DISABLED":"1","TAU2_DATA_DIR":str(UPSTREAM/"data"),
             "LITELLM_LOCAL_MODEL_COST_MAP":"True","LOGURU_LEVEL":"CRITICAL"}
        proc=subprocess.run([str(ROOT/".upstream/agentchange-venv/bin/python"),str(Path(__file__).resolve()),"--child"],
            cwd=tmp,env=env,capture_output=True,text=True)
    if proc.returncode:
        raise RuntimeError("Native replay failed: "+proc.stderr.splitlines()[-1])
    rows=json.loads(proc.stdout)
    OUTPUT.parent.mkdir(parents=True,exist_ok=True)
    OUTPUT.write_text(json.dumps(rows,indent=2)+"\n")
    print(json.dumps(rows["summary"]["all"]["all"],indent=2))


if __name__=="__main__":
    main()
