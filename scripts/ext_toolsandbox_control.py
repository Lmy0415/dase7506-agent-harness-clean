"""Offline controls in Apple's pinned ToolSandbox, using reviewed synthetic Wi-Fi tool calls."""
import argparse
import ast
import copy
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
UP = ROOT / ".upstream/ToolSandbox"
PIN = "c8571d7854316d2e1c5f288e59fe1e34e53f6dd1"
VENV = ROOT / ".upstream/toolsandbox-venv"
DEST = ROOT / "results/external_validation/toolsandbox_controls.json"


def catalog():
    counts = {}
    names = []
    for src in sorted((UP / "tool_sandbox/scenarios").glob("*_scenarios.py")):
        parsed = ast.parse(src.read_text())
        sub = [k.value.value for node in ast.walk(parsed)
               if isinstance(node, ast.Call) and getattr(node.func,"id","") == "ScenarioExtension"
               for k in node.keywords if k.arg=="name" and isinstance(k.value,ast.Constant)]
        if sub:
            assert len(sub)==len(set(sub))
            counts[src.stem] = {"named_literal_scenarios":len(sub),
                                "unique_after_removing_alt":len({re.sub(r"_alt$","",n) for n in sub})}
            names.extend(sub)
    # Some official scenarios are created inside comprehensions under additional variable names.
    return {"literal_scenarios_by_source":counts,"literal_distinct_names":len(set(names))}


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,default=str,separators=(",",":")).encode()).hexdigest()


def child():
    if any(k.endswith(("API_KEY","ACCESS_TOKEN")) for k in os.environ):
        raise RuntimeError("The controls require a credential-free process")
    import errno
    import socket
    with socket.socket() as s:
        try:
            s.connect(("127.0.0.1",9))
        except OSError as exc:
            if exc.errno not in (errno.EPERM,errno.EACCES):
                raise RuntimeError("No OS-enforced network isolation")
        else:
            raise RuntimeError("Local network access is enabled")
    sys.path.insert(0,str(UP))
    from tool_sandbox.common.execution_context import DatabaseNamespace as DB, RoleType as R, get_current_context, set_current_context
    from tool_sandbox.common.message_conversion import Message
    from tool_sandbox.common.tool_discovery import ToolBackend
    from tool_sandbox.roles.base_role import BaseRole
    from tool_sandbox.roles.execution_environment import ExecutionEnvironment
    from tool_sandbox.roles.openai_api_agent import OpenAIAPIAgent
    from tool_sandbox.scenarios.single_tool_call_scenarios import named_single_tool_call_scenarios
    from tool_sandbox.scenarios.multiple_tool_call_scenarios import named_multiple_tool_call_scenarios
    from tool_sandbox.scenarios.multiple_user_turn_scenarios import named_multiple_user_turn_scenarios
    from tool_sandbox.scenarios.insufficient_information_scenarios import named_insufficient_information_scenarios
    from openai.types.chat.chat_completion_message_tool_call import ChatCompletionMessageToolCall, Function

    def tool(identity,name,args):
        return ChatCompletionMessageToolCall(id=identity,type="function",
            function=Function(name=name,arguments=json.dumps(args)))

    def call(identity,on):
        return tool(identity,"set_wifi_status",{"on":on})

    class Frozen(Exception):
        pass

    class ScriptAgent(OpenAIAPIAgent):
        def __init__(self, replies):
            self.replies = iter(replies)
            self.packets = []

        def model_inference(self, openai_messages, openai_tools):
            self.packets.append(copy.deepcopy(openai_messages))
            reply = next(self.replies)
            if reply is None:
                raise Frozen
            msg = SimpleNamespace(content=reply if isinstance(reply,str) else None,
                                  tool_calls=reply if isinstance(reply,list) else None)
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    class EndUser(BaseRole):
        role_type=R.USER

        def respond(self, ending_index=None):
            self.add_messages([Message(sender=R.USER,recipient=R.EXECUTION_ENVIRONMENT,
                content="end_conversation()")])

    def wifi(ctx):
        return bool(ctx.get_database(DB.SETTING)["wifi"][-1])

    def receipts(messages):
        return [(m["tool_call_id"],m["content"]) for m in messages if m["role"]=="tool"]

    series = named_single_tool_call_scenarios(ToolBackend.DEFAULT)
    scenario = series["wifi_off"]
    names = {}
    for kind, group in (("single",lambda _:series),("multi_tool",named_multiple_tool_call_scenarios),
                        ("multi_turn",named_multiple_user_turn_scenarios),
                        ("insufficient",named_insufficient_information_scenarios)):
        scenarios = group(ToolBackend.DEFAULT)
        if kind=="multi_tool":
            settings_tasks=scenarios
        if kind=="multi_turn":
            reversal=scenarios["update_contact_relationship_with_relationship_twice_multiple_user_turn"]
        ns = list(scenarios)
        names[kind] = {"names":len(ns),"minus_alt":len({re.sub(r"_alt$","",n) for n in ns})}
    env=ExecutionEnvironment()
    roles=lambda agent: {R.AGENT:agent,R.USER:EndUser(),R.EXECUTION_ENVIRONMENT:env}
    grades={}
    for label, commands in [("applied",[[call("c1",False)],"Wifi is turned off"]),
                            ("claim_only",["Wifi is turned off"])]:
        a=ScriptAgent(commands)
        end=scenario.play(roles(a),scenario_name=label)
        ev=scenario.evaluation.evaluate(execution_context=end,max_turn_count=scenario.max_messages)
        grades[label]={"final_wifi":wifi(end),"milestone":ev.milestone_similarity,
                       "minefield":ev.minefield_similarity,"agent_requests":len(a.packets)}
    assert grades["applied"]["milestone"] == 1 and grades["claim_only"]["milestone"] < 1
    assert not grades["applied"]["final_wifi"] and grades["claim_only"]["final_wifi"]

    def pause(batch):
        a=ScriptAgent([batch,None])
        try: scenario.play(roles(a),scenario_name="freeze_at_next_native_request")
        except Frozen: return copy.deepcopy(get_current_context()),a.packets[-1]
        raise ValueError("Native decision boundary not reached")

    prefix, packet=pause([call("c1",False)])
    tag="Turn Wi-Fi back on."
    state=prefix.to_dict(serialize_console=False)
    wire_hash=digest(packet)
    # Independent contexts include the console via upstream deepcopy, beyond the database fingerprint.
    h0=copy.deepcopy(prefix)
    updated=copy.deepcopy(prefix)
    assert h0.to_dict(serialize_console=False)==updated.to_dict(serialize_console=False)==state
    set_current_context(updated)
    BaseRole.add_messages([Message(sender=R.USER,recipient=R.AGENT,content=tag)])
    agent=ScriptAgent([[call("c2",True)],"Wi-Fi is back on."])
    agent.respond()
    assert agent.packets[0][:-1]==packet and agent.packets[0][-1]=={"role":"user","content":tag}
    env.respond()
    agent.respond()
    assert wifi(get_current_context()) and not wifi(h0)
    assert [i for i,_ in receipts(agent.packets[0])]==["c1"]
    assert [i for i,_ in receipts(agent.packets[1])]==["c1","c2"]
    # A plain user turn after the assistant confirmation adds no new tool receipt.
    BaseRole.add_messages([Message(sender=R.USER,recipient=R.AGENT,content="Thanks.")])
    after=ScriptAgent(["You're welcome."])
    after.respond()
    assert receipts(after.packets[0])==receipts(agent.packets[1])

    mixed, received=pause([call("first",False),call("second",False)])
    rec=receipts(received)
    msgs=[m for m in BaseRole.get_messages() if m.sender==R.EXECUTION_ENVIRONMENT and m.recipient==R.AGENT]
    by_id={m.openai_tool_call_id:m for m in msgs}
    assert not wifi(mixed) and rec[0][0]=="first" and rec[1][0]=="second" and len(rec)==2
    assert by_id["first"].tool_call_exception is None and by_id["second"].tool_call_exception is not None
    assert rec[0][1]==by_id["first"].content and rec[1][1]==by_id["second"].content
    # Three official device tasks share the same dependency (power saving restricts the feature).
    prerequisites=[]
    for feature,setter,column in (("wifi","set_wifi_status","wifi"),
                                  ("cellular","set_cellular_service_status","cellular"),
                                  ("location","set_location_service_status","location_service")):
        task=settings_tasks[f"turn_on_{feature}_low_battery_mode"]
        off=tool("lowoff","set_low_battery_mode_status",{"on":False})
        on=tool("featureon",setter,{"on":True})
        modes={}
        for mode,script in (("serial",[[off],[on],None]),("parallel",[[off,on],None])):
            a=ScriptAgent(script)
            try:
                task.play(roles(a),scenario_name=feature+"_"+mode)
            except Frozen:
                ctx=get_current_context()
                choices=ctx.get_database(DB.SETTING)
                results=receipts(a.packets[-1])
                modes[mode]={"feature":bool(choices[column][-1]),"low_battery":bool(choices["low_battery_mode"][-1]),
                             "receipt_order":[i for i,_ in results],"succeeded":sum("Error:" not in val for _,val in results),
                             "failed":sum("Error:" in val for _,val in results)}
            else: raise ValueError("Missing final request")
        assert modes["serial"]=={"feature":True,"low_battery":False,"receipt_order":["lowoff","featureon"],"succeeded":2,"failed":0}
        assert modes["parallel"]=={"feature":False,"low_battery":False,"receipt_order":["featureon","lowoff"],"succeeded":1,"failed":1}
        prerequisites.append({"official_scenario":f"turn_on_{feature}_low_battery_mode",**modes})

    # The official user instructions explicitly ask to reverse two earlier writes *after* completion.
    # The agent learns the identities solely from the visible search receipt.
    revision_text="Please change those same contacts back to friends."
    audited=[]
    class ReversalUser(EndUser):
        def respond(self,ending_index=None):
            turn=len(audited)
            if turn<2:
                status=get_current_context().get_database(DB.CONTACT)["relationship"].to_list()
                audited.append({"friends":status.count("friend"),"enemies":status.count("enemy")})
                text="Please mark those friends as enemies." if turn==0 else revision_text
                self.add_messages([Message(sender=R.USER,recipient=R.AGENT,content=text)])
            else: super().respond(ending_index)
    class ReversalAgent(ScriptAgent):
        def __init__(self):
            super().__init__([])
            self.targets=[]
        def model_inference(self,openai_messages,openai_tools):
            self.packets.append(copy.deepcopy(openai_messages))
            i=len(self.packets)-1
            if i==0:
                batch=[tool("lookup","search_contacts",{"relationship":"friend"})]
            if i==1:
                self.targets=ast.literal_eval(receipts(openai_messages)[-1][1])
                assert len(self.targets)==2
            if i in {2,4}:
                rel="enemy" if i==2 else "friend"
                batch=[tool(f"change{i}_{j}","modify_contact",{"person_id":r["person_id"],"relationship":rel})
                       for j,r in enumerate(self.targets)]
            if i in {0,2,4}: msg=SimpleNamespace(content=None,tool_calls=batch)
            else:
                people=" and ".join(r["name"] for r in self.targets)
                text=people if i==1 else (people+" are now your enemies" if i==3 else people+" are now your friends again.")
                msg=SimpleNamespace(content=text,tool_calls=None)
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
    rev=ReversalAgent()
    end=reversal.play({R.AGENT:rev,R.USER:ReversalUser(),R.EXECUTION_ENVIRONMENT:env},
                      scenario_name="official_relationship_reversal")
    ev=reversal.evaluation.evaluate(execution_context=end,max_turn_count=reversal.max_messages)
    visible=rev.packets[4]
    assert visible[-1]=={"role":"user","content":revision_text}
    ids=[i for i,_ in receipts(visible)]
    assert ids==["lookup","change2_0","change2_1"]
    endrel=end.get_database(DB.CONTACT)["relationship"].to_list()
    assert audited[1]["friends"]==audited[0]["friends"]-2 and audited[1]["enemies"]==audited[0]["enemies"]+2
    assert audited[0]=={"friends":endrel.count("friend"),"enemies":endrel.count("enemy")}
    if ev.milestone_similarity!=1: raise ValueError(f"Official reversal score {ev.milestone_similarity}")
    reversal_results={"native_task":"update_contact_relationship_with_relationship_twice_multiple_user_turn",
        "native_milestone_score":ev.milestone_similarity,"returned_friends":len(rev.targets),
        "changed_to_enemy":2,"changed_back_to_friend":2,"agent_requests":len(rev.packets),
        "latest_tool_receipts_visible_at_post_completion_update":2,"tool_receipts_repeated":0,
        "researcher_invented_task":False,"user_role":"fixed script instantiates official post-completion request"}
    info=catalog()
    info["runtime_base_scenarios"]=names
    n=sum(v["names"] for v in names.values())
    from tool_sandbox.scenarios import named_scenarios
    full = named_scenarios(ToolBackend.DEFAULT)
    assert len(full)==8*n
    info["registered_with_seven_generated_variants"]=len(full)
    info["reviewed_replacement_of_prior_write"] = {
        "matched_base_scenarios":1,"distinct_local_families":1,
        "scenario":"update_contact_relationship_with_relationship_twice_multiple_user_turn",
        "timing":"after completion","fresh_unobserved_families_after_this_control":0}
    info["explicit_today_then_tomorrow_weather_followup"] = {
        "matched_base_scenarios":3,"shared_request_families":1,
        "requires_external_rapidapi_for_real_weather":True}
    info["eligible_new_families_with_independently_observed_native_receipt_defect"]=0
    return {"upstream_commit":PIN,"catalog":info,"official_wifi_off":grades,"official_post_completion_reversal":reversal_results,
        "official_power_prerequisite_probes":prerequisites,
        "post_write_revised_instruction_control":{"origin":"researcher-scheduled after official wifi_off first tool response",
            "identical_prefix_copies":True,"original_request_sha256":wire_hash,"receipts_at_update":len(receipts(agent.packets[0])),
            "receipts_after_next_action":len(receipts(agent.packets[1])),"previously_presented_unchanged_on_followup":True,
            "all_call_ids_unique":True,"receipt_precedes_update":True,"control_final_wifi":wifi(h0),"revised_final_wifi":True},
        "native_mixed_parallel_result":{"requested":2,"explicit_success":1,"explicit_failure":1,"receipt_ids_match":True,
            "retained_successful_state_change":not wifi(mixed),"original_call_order_preserved_in_this_case":True,
            "final_wifi":wifi(mixed),"uniform_rollback":False},
        "provider_calls":0,"model_spend_usd":0,"simulator":"ToolSandbox local device settings",
        "runtime_packages":{p.metadata["Name"]:p.version for p in sorted(importlib.metadata.distributions(),key=lambda x:x.metadata["Name"].lower())}}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child",action="store_true")
    opts=parser.parse_args()
    if opts.child:
        print(json.dumps(child(),indent=2,sort_keys=True))
    else:
        if subprocess.check_output(["git","-C",str(UP),"rev-parse","HEAD"],text=True).strip()!=PIN or subprocess.run(
            ["git","-C",str(UP),"diff","--quiet","HEAD","--","tool_sandbox"]).returncode:
            raise ValueError("Expected the unmodified pinned official ToolSandbox package")
        with tempfile.TemporaryDirectory() as h:
            # Native runner executes only the fixed, reviewed function-call payloads above.
            # Remove account environment, exclude local credentials, and deny every network operation.
            profile='(version 1)(allow default)(deny network*)(deny file-read* (regex #"/\\.env($|\\.)"))'
            proc=subprocess.run(["/usr/bin/sandbox-exec","-p",profile,str(VENV/"bin/python"),"-I","-B",
                  str(Path(__file__).resolve()),"--child"],env={"HOME":h,"TMPDIR":h,"PATH":"/usr/bin:/bin",
                  "PYTHONHASHSEED":"0","TZ":"UTC","POLARS_MAX_THREADS":"1","OPENBLAS_NUM_THREADS":"1"},
                cwd=h,text=True,stdout=subprocess.PIPE)
            proc.check_returncode()
            data=json.loads(proc.stdout)
            DEST.parent.mkdir(parents=True,exist_ok=True)
            DEST.write_text(json.dumps(data,indent=2,sort_keys=True)+"\n")
            print(json.dumps({k:v for k,v in data.items() if k!="runtime_packages"},indent=2))
