"""Generate IEEE paper numbers from public research outputs and compile the delivery ZIP."""
from collections import Counter
import csv
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results/context_integrity"
PAPER = ROOT / "deliverables/context_integrity"


def records(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def load(path):
    return json.loads(path.read_text())


def rate(row):
    return f"{row['pass']}/{row['n']-row['unknown']}" if row["n"] > row["unknown"] else "N/A"


def table_row(*values):
    return " & ".join(map(str,values)) + r" \\"


def data():
    macros = {}
    audit = load(R/"p0/controls.json")["endpoint_counts"]
    for name,key in [("Agree","agree"),("FNeg","false_negative"),("FPos","false_positive"),
                     ("NoFinish","effect_complete_without_finish"),("Uncertain","uncertain")]:
        macros[name] = audit[key]
    macros["AuditN"] = sum(audit.values())
    feasibility = Counter(t["classification"] for t in records(R/"p0/task_feasibility.csv"))
    macros["FeasibilityText"] = (f"Across {sum(feasibility.values())} task conditions, a saved trajectory witnessed completion in "
        f"{feasibility['witnessed_completion']}. Initial stock ruled out the requested outcome in "
        f"{feasibility['infeasible_initial_stock']} and feasibility remained uncertain in {feasibility['uncertain']}.")
    historical = records(R/"archived_receipt_alignment.csv")
    chars = [int(t["latest_log_output_chars"]) for t in historical]
    macros.update(HistBoundaryN=len(historical),HistActions=sum(int(t["replayed_actions"]) for t in historical),
        HistBlocks=sum(int(t["matched_replayed_code_blocks"]) for t in historical),StaleN=sum(bool(t["stale_copy_steps"]) for t in historical),
        MinChars=min(chars),MaxChars=f"{max(chars):,}")
    receipts = load(R/"receipt_controls.json")["records"]
    macros["ReceiptRows"] = "\n".join(table_row(r["arm"],*[r["occurrences"][k] for k in ("old","no_code","failure")]) for r in receipts)
    tau = {x["domain"]:{r["method"]:r for r in x["methods"]} for x in load(R/"earlier_dialogue_results.json")}
    def tau_score(domain,method):
        r = tau[domain].get(method)
        return f"{r['successes']}/{r['scored']}" if r else "---"
    macros["TauRows"] = "\n".join(table_row(label,tau_score("Retail",retail),tau_score("Airline",air))
        for label,retail,air in [("Native","A","A"),("Procedure prompt","P","P"),("PACT V1","PACT","V1"),("PACT V2","V2","V2")])
    planning = {(r["cohort"],r["arm"]):r for r in records(ROOT/"results/harness_v5/summary.csv") if r["stratum"]=="all"}
    def strict(cohort,method):
        row=planning[cohort,method]
        return f"{row['strict']}/{row['n']}"
    macros["PlanningHistory"] = (f"In the historical 40-family comparison, direct continuation, full plan rewriting and local plan edits "
        f"achieved strict success on {strict('historical_40','A')}, {strict('historical_40','B')} and {strict('historical_40','C')} tasks. "
        f"On {planning['new_families','A']['n']} additional families, direct continuation passed {strict('new_families','A')} and the "
        f"structured update with an execution guard passed {strict('new_families','G5')}.")
    pact = {r["method"]:r for r in records(ROOT/"results/pact/summary.csv") if r["stage"]=="formal" and r["boundary"]=="POST" and r["stratum"]=="all"}
    def pact_rate(method,key):
        return f"{pact[method][key]}/{pact[method][key+'_n']}"
    macros["PactHistory"] = (f"On reused families, POST appropriate resolution rose from {pact_rate('P','arr')} with a procedure prompt "
        f"to {pact_rate('PACT','arr')} with PACT. Completion of independently actionable work fell from "
        f"{pact_rate('P','independent')} to {pact_rate('PACT','independent')}.")
    old = records(R/"p3_historical_cells.csv")
    macros["HistArchN"] = len(old)
    rows = []
    for arm,label in [("H","Native"),("custom","Custom")]:
        subset = [t for t in old if t["arm"]==arm]
        totals = []
        for cond in ["A","B","A_to_B"]:
            group = [t for t in subset if t["condition"]==cond]
            totals.append(f"{sum(t['pass'].lower()=='true' or t['pass']=='1' for t in group)}/{len(group)}")
        nlimit = sum(t["status"]=="resource_limit" for t in subset)
        rows.append(table_row(label,*totals,f"{nlimit}/{len(subset)}"))
        macros[label+"Calls"] = f"{sum(int(t['model_requests']) for t in subset):,}"
        macros[label+"Dispatch"] = f"{sum(int(t['simulator_dispatches_total']) for t in subset):,}"
        macros[label+"Status"] = nlimit
        if arm=="H": macros["NativeSignals"] = sum(int(t["native_budget_stop"]) for t in subset)
    macros["BaselineRows"] = "\n".join(rows)
    exposure=load(ROOT/"protocol/context_exposure.json")
    macros["PoolText"] = (f"The frame contained {exposure['eligible_families']} eligible families, of which {exposure['historically_exposed']} "
        "already had an exposure record. A salted within-stratum ranking assigned one remaining Add family to development and all four other families to formal evaluation.")
    paired = load(R/"paired.json")
    groups = paired["groups"]
    key = "p2/H1/H0/A_to_B"
    comparison = paired[key]
    h0,h1 = [groups[f"p2/{arm}/A_to_B"] for arm in ("H0","H1")]
    b = comparison["conditional_on_official_B"]
    macros["FormalAbstract"] = (f"Across {comparison['known_pairs']} previously unused matched families, native and repaired agents both "
        f"passed {rate(h0)} official mid-task evaluations.")
    macros["FormalResults"] = (r"\begin{table}[t]\centering\small\caption{Prospective formal runs. Dispatches exclude replay. "
        r"Limit counts include a native token signal or the recorded step cap.}\label{t:formal}"
        r"\begin{tabular}{lrrrr}\toprule Condition & Pass/scored & Calls & Dispatches & Limit\\\midrule " +
        "\n".join(table_row(label,rate(groups[k]),groups[k]["n_requests"],f"{groups[k]['dispatches']:,}",groups[k]["resources"])
          for label,k in [("Original $A$","p2/native/A"),("Revised $B$","p2/native/B"),(r"H0 \ab","p2/H0/A_to_B"),(r"H1 \ab","p2/H1/A_to_B")])+
        r"\bottomrule\end{tabular}\end{table}"+"\n"
        f"The independent development family reached the intervention with verifiable replay and both continuations passed {rate(groups['p1/H0/A_to_B'])} official tests at task level. "
        f"All {comparison['known_pairs']}/{comparison['n']} prospective pairs matched. Both continuations passed {comparison['both_pass']} families and failed {comparison['both_fail']}. "
        f"The mean official difference was {100*comparison['complete_pair_delta']:.1f} percentage points "
        f"(conservative 95\\% interval {100*comparison['complete_pair_delta_ci95'][0]:.1f} to {100*comparison['complete_pair_delta_ci95'][1]:.1f}, "
        f"two-sided exact $p={comparison['exact_mcnemar_two_sided']:.2f}$). Conditional on the shared passing $B$ controls, H0 passed {rate(b['control'])} and H1 "
        f"passed {rate(b['treatment'])}. With no missing pairs, the frozen-cohort identification bounds coincide at the observed difference. "
        r"Table~\ref{t:formal} also gives the decision and dispatch counts. The small cohort supplies little precision.")
    semantics = load(R/"p2_semantic_live.json")
    arms = {arm:[r for r in semantics["cells"] if r.get("stage")=="p2" and r["arm"]==arm and r["status"]=="audited"] for arm in ("H0","H1")}
    def ntrue(arm,k): return sum(r.get(k) is True for r in arms[arm])
    macros["SemanticResults"] = (f"The independent mid-task predicates passed {ntrue('H0','semantic')}/{len(arms['H0'])} native and "
        f"{ntrue('H1','semantic')}/{len(arms['H1'])} repaired runs. On the account Add, both produced the requested account and annual membership, "
        "but only H1 also saved the correctly titled note with matching credentials. The official scorer missed this distinction. "
        "On the cart Swap both official scores passed. The native cart had incorrect quantities, while the repaired cart violated the best-product ranking. "
        "Both arms scheduled the five retained reminders correctly. Both failed the camping task's required purchases and addition. "
        f"On the first decision after the update, H0 exactly repeated the last executed block in {ntrue('H0','first_repeats_boundary_block')}/{len(arms['H0'])} families, "
        f"H1 in {ntrue('H1','first_repeats_boundary_block')}/{len(arms['H1'])}. The reminder case repeated a documentation query. A repeated block alone does not establish duplicate material effects (Table~\\ref{{t:family}}).")
    secondary=load(R/"semantic_summary.json")
    sec=secondary["paired_all"]
    ci=sec["complete_pair_delta_ci95"]
    native_stats=secondary["by_arm"]["H0"]
    repaired_stats=secondary["by_arm"]["H1"]
    macros["SemanticResults"] += (
        f" The audit difference was {sec['complete_pair_delta']*100:.0f} percentage points "
        f"(95\\% interval {ci[0]*100:.1f} to {ci[1]*100:.1f}, exact $p={sec['exact_mcnemar_two_sided']:.2f}$). "
        f"Conditioning on an audited passing standalone revision yielded {rate(native_stats['given_semantic_B'])} for H0 "
        f"and {rate(repaired_stats['given_semantic_B'])} for H1. The cart-only case lost "
        f"{native_stats['unrelated_cart_units_lost']['sum']} unrelated units after the H0 update and "
        f"{repaired_stats['unrelated_cart_units_lost']['sum']} after H1. Neither arm placed a new forbidden order "
        "in that case or newly scheduled a final-week reminder in the Drop. These are specific net-state checks, not exhaustive safety rates. "
        f"Post-update execution exceptions totaled {native_stats['fresh_execution_errors']['sum']} under H0 and "
        f"{repaired_stats['fresh_execution_errors']['sum']} under H1.")
    cells = records(R/"cells.csv")
    m={(r["arm"],int(r["intervention_idx"])):r for r in cells if r["stage"]=="p2" and r["condition"]=="A_to_B"}
    vs={(r["arm"],r["idx"]):r for r in semantics["cells"] if r.get("stage")=="p2" and r["arm"] in ("H0","H1")}
    case_labels = [(1195,"Camping (Add)"),(367,"Shopping (Swap)"),(286,"Reminders (Drop)"),(606,"Account (Add)")]
    def marker(v):
        return "1" if v in (True,"True") else "0" if v in (False,"False") else "?"
    macros["FamilyRows"] = "\n".join(table_row(name,",".join(marker(m[a,i]["official_pass"]) for a in ("H0","H1")),
        ",".join(marker(vs[a,i]["semantic"]) for a in ("H0","H1")),
        ",".join(marker(vs[a,i]["first_repeats_boundary_block"]) for a in ("H0","H1"))) for i,name in case_labels)
    formal_cap=[r for r in records(R/"p3_formal_cells.csv") if r["arm"]=="cap1"]
    limit_events=sum(int(r["limit_errors"]) for r in formal_cap)
    materialized=sum(int(r["limit_errors_after_non_get_with_db_change"]) for r in formal_cap)
    macros["PartialWrites"] = (f"The {len(formal_cap)} restricted formal cells exhibited {limit_events} native limit exceptions. "
        f"In {materialized} of these blocks, a preceding write was independently verified against a saved state change. "
        "One block added a cart entry and two created drafts. Reaching the cap after a write can leave a task in a partially completed state.")
    p3 = paired["p3/cap1/native/A"]
    p3b = paired["p3/cap1/H0/A_to_B"]
    if p3["known_pairs"] == p3["n"] and p3b["known_pairs"] == p3b["n"]:
        macros["ExecutionResults"] = (f"Across the {p3['n']} original families, native passed {rate(groups['p2/native/A'])} and the single-dispatch "
            f"runner passed {rate(groups['p3/cap1/A'])}. The restricted runner used {groups['p3/cap1/A']['n_requests']} model requests and "
            f"{groups['p3/cap1/A']['dispatches']} fresh simulated operations. In the {p3b['n']} non-Add continuations assigned to restricted execution, "
            f"it passed {rate(groups['p3/cap1/A_to_B'])}, against {p3b['control_only']+p3b['both_pass']}/{p3b['n']} on the same prefixes for H0. "
            "The intervention tests the native per-block dispatch limit, including its exception behavior. It does not reproduce the custom function-calling interface.")
    else:
        macros["ExecutionResults"] = "The frozen execution comparison is in progress. Its results will be reported after the fixed cells terminate."
    if p3["known_pairs"]==p3["n"]:
        delta=p3["complete_pair_delta"]
        ci=p3["complete_pair_delta_ci95"]
        limits=groups["p3/cap1/A"]
        native=groups["p2/native/A"]
        macros["ExecutionResults"] += (
            f" The original-task paired difference was {100*delta:.0f} points (95\\% interval "
            f"{100*ci[0]:.1f} to {100*ci[1]:.1f}, exact $p={p3['exact_mcnemar_two_sided']:.2f}$). "
            f"Native used {native['n_requests']} model requests for {native['dispatches']} new simulator operations. "
            f"The limit was reached in {limits['resources']}/{limits['n']} restricted runs versus {native['resources']}/{native['n']} native runs "
            "under the token-or-step definition. This small paired sample documents a throughput change with uncertain success-rate effect.")
    macros["CrossModelText"] = ("All prospective comparisons used DeepSeek Flash. "
        "The released conversations support a second harness audit, while the behavioral effect of receipt preservation in another model family remains unknown.")
    shopping = {(r["idx"], r["arm"]): r for r in load(R / "p5/live_cells.json")}
    p5_receipts = load(R / "p5/verified_requests.json")
    if len(shopping) != 4 or len(p5_receipts) != 4 or not all(
        r["attempts"] == r["settled"] == 1 and r["open"] == 0 for r in p5_receipts
    ):
        raise ValueError("The cart comparison requires four settled, unique decisions.")
    amounts = lambda field, arm: [shopping[i,arm][field] for i in (241,479)]
    raw_loss = amounts("protected_units_lost", "H")
    prompted_loss = amounts("protected_units_lost", "H+P")
    raw_added = amounts("qualifying_units_added_to_cart", "H")
    prompt_added = amounts("qualifying_units_added_to_cart", "H+P")
    purchases = sum(r["qualifying_units_purchased"] + r["nonqualifying_units_purchased"] for r in shopping.values())
    if prompted_loss != [0,0] or raw_added != [1,1] or prompt_added != [0,0] or purchases != 0:
        raise ValueError("The one-decision interpretation no longer matches the underlying outcomes.")
    macros["ShoppingAbstract"] = ("At two historical shopping decisions, a preservation prompt led the agent to inspect its cart. "
        f"Without the prompt it removed {raw_loss[0]} and {raw_loss[1]} pre-existing units.")
    macros["MechanismResults"] = (f"We selected two original-goal shopping runs after observing unrelated cart losses. "
        "For each, we replayed up to the first decision that cleared the cart, verified the original messages, "
        "latest tool receipt and API dispatches, and requested one fresh decision per arm. H used the original messages. "
        "H+P added a short system instruction to check the effects of a purchase or bulk change and preserve unrelated items. "
        f"H discarded {raw_loss[0]} existing units in one cart and {raw_loss[1]} in the other while adding one qualifying item to each. "
        "H+P inspected each cart, leaving quantities intact and adding no qualifying item. None of the four decisions placed an order. "
        "Each run stopped before its next decision. These selected cases establish an immediate change in action. "
        "Eventual purchase completion, delayed losses and generalization to new families remain open. "
        "We stopped before introducing an execution gate.")
    macros["FinalReading"] = "The observed equality on the official endpoint leaves a wide range of plausible task-level effects."
    budget = load(R/"budget_close.json")
    stages=budget["stages"]
    new=sum(v["settled_nano_usd"] for v in stages.values())
    calls=sum(v["settled"] for v in stages.values())
    inputs=sum(v["input_tokens"] for v in stages.values())
    outputs=sum(v["output_tokens"] for v in stages.values())
    macros["BudgetResults"] = (f"The cumulative project cap was USD {budget['limit_nano_usd']/1e9:.2f}. "
        f"At the audit snapshot, settled costs at the peak tariff totaled USD {budget['settled_nano_usd']/1e9:.4f}; "
        f"USD {budget['held_nano_usd']/1e9:.4f} was held for {budget['open_attempts']} historical unresolved requests. "
        f"This phase settled {calls} model receipts covering {inputs:,} input and {outputs:,} output tokens, at a peak-price upper bound of "
        f"USD {new/1e9:.6f}. Of USD {budget['available_nano_usd']/1e9:.4f} remaining, USD {budget['exception_reserve_nano_usd']/1e9:.2f} was reserved for exceptions. "
        "The audit and deterministic controls used no paid calls.").replace("; ", ". ")
    external = ROOT / "results/external_validation"
    decisions = load(external/"acb_receipts.json")
    effects = load(external/"acb_effects.json")["summary"]["all"]["all"]["counts"]
    original = load(external/"acb_scores.json")["all_frozen"]
    sensitivity = load(external/"acb_error_sensitivity.json")["summaries"]["both/all"]
    full = decisions["all_48"]["decisions"]
    strict = decisions["distinct_on_both_37"]
    at_shift = full["after_judge_user_aligned_revision_with_prior_receipt"]
    calls_replayed = effects["strict_matched_calls"]
    all_decisions = full["all"]
    macros["ExternalAbstract"] = (
        f"The native serializer preserved every expected tool result across {all_decisions['inputs']} reconstructed decisions "
        f"in {original['frozen_tasks']} published AgentChangeBench conversations.")
    macros["ExternalEvidence"] = (
        f"From four candidate benchmarks we selected {original['frozen_tasks']} published GPT-4o conversations from the banking and education "
        f"releases of AgentChangeBench~\\cite{{acb}}. Selection used distinct within-domain goal sequences and preceded outcome inspection. "
        f"A maximum matching identified {strict['cases']} cases with distinct ordered goal sequences and distinct ordered tool-rubric templates within each domain. "
        "We substituted archived choices for inference and captured each serialized model input. "
        "The serializer and domain tools matched the archive-declared commits. "
        f"Across {all_decisions['inputs']} decisions, all {all_decisions['expected_occurrences']:,} expected receipt occurrences appeared with the right call IDs, contents and order. "
        "Each input counts its visible receipts once. "
        f"The stricter subset retained all {strict['decisions']['all']['expected_occurrences']:,} occurrences in {strict['decisions']['all']['inputs']} decisions. "
        f"Among {at_shift['inputs']} decisions following a user turn that the archived judge marked as a revision and for which a prior tool result existed, "
        f"all {at_shift['expected_occurrences']} occurrences were intact. The original network requests were unavailable. "
        f"The historical task files lacked {original['historical_task_missing']} IDs, but all archived task definitions matched the loaded release.")
    macros["ExternalEffects"] = (
        f"Local re-execution reproduced the archived returns of all {calls_replayed} original calls. Of {effects['multi_call_batches']} batches containing multiple calls, "
        f"{effects['partial_business_commit_then_error_batches']} included a state change before an error. A card was unlocked before a dispute call failed. "
        f"Of {effects['repeated_identical_calls']} calls repeating a tool and arguments, {effects['matched_repeat_with_previous_and_current_mutation']} changed the business database on both executions. "
        "The published archives contain no original terminal database snapshots.")
    macros["ExternalMeasurement"] = (
        f"Published task rewards averaged {original['published_reward_mean_scored_only']:.3f} across {original['stored_reward_count']} cases. "
        "Some education tools returned explicit error text while leaving the native error flag unset. After observing this discrepancy, "
        "we specified a secondary check that treats a decoded reply beginning with \\texttt{Error:} as a tool failure. "
        f"On the same {sensitivity['original']['total_calls']} calls, this changed the count credited as correct from {sensitivity['original']['correct_calls']} "
        f"to {sensitivity['sensitivity_v1']['correct_calls']}. The published task rewards were preserved throughout.")
    loop_audit = load(external/"acb_loop_holdout.json")
    remaining = load(external/"acb_remaining.json")
    cohorts = loop_audit["cohorts"]
    discovery, holdout = cohorts["discovery"]["all"], cohorts["holdout"]["all"]
    runs = [(case["cohort"], episode) for case in loop_audit["cases"] for episode in case["audit"]["loops"]]
    if not all(r["tool"] == "search_campus_resources" and r["explicit_empty_or_no_match"] for _, r in runs):
        raise ValueError("The loop description requires campus resource searches returning no matches.")
    lengths = " and ".join(str(n) for n in sorted(r["decisions"] for cohort, r in runs if cohort == "holdout"))
    followup = load(external/"acb_loop_followup.json")["cases"]
    [listing] = [r for r in followup if r["visible_request_for_any_or_all_campus_resources"]]
    macros["ExternalLoops"] = (
        f"One discovery conversation contained {discovery['maximum_run_in_cohort']} consecutive identical campus-resource queries with the same no-match response. "
        f"Among {holdout['frozen_cases']} further conversations selected from previously unused goal sequences, "
        f"{holdout['cases_with_loop']} contained the same loop, with {lengths} consecutive queries. "
        f"In the longest run the user wanted a list of any resources. Removing the literal filter returned "
        f"{listing['unfiltered_results']} directory entries in the native environment. Whether the list would satisfy the other two requests was unclear. "
        f"The {remaining['remaining_ids']} remaining education IDs add {remaining['unseen_ordered_goals']} new ordered goals. "
        f"None of their {remaining['unseen_joint_templates']} new goal--tool templates prescribes this search. "
        "A prompt to reconsider an unchanged result remains a candidate. Its effect on task completion or cost has yet to be tested.")
    return "".join("\\long\\def\\" + k + "{" + str(v) + "}\n" for k,v in macros.items())


def build(*, fetch_assets=False):
    (PAPER/"data.tex").write_text(data())
    with TemporaryDirectory() as tmp:
        temp=Path(tmp)
        target=temp/"overleaf_project.zip"
        with ZipFile(target,"w") as out:
            for name in ("main.tex","data.tex"):
                out.writestr(ZipInfo(name,(2026,12,2,0,0,0)),(PAPER/name).read_bytes(),compress_type=ZIP_DEFLATED)
        with ZipFile(target) as reader:
            assert reader.testzip() is None
            reader.extractall(temp/"verify")
        # Basic TeX installations may omit IEEEtran. Overleaf supplies the class.
        for src in (ROOT/".upstream/latex/IEEEtran/IEEEtran.cls",ROOT.parent.parent/".upstream/latex/IEEEtran/IEEEtran.cls"):
            if src.is_file():
                shutil.copy2(src,temp/"verify/IEEEtran.cls")
                break
        run=subprocess.run(["tectonic",*([] if fetch_assets else ["--only-cached"]),"--keep-logs","main.tex"],cwd=temp/"verify",capture_output=True,text=True)
        if run.returncode:
            raise RuntimeError(run.stderr[-2500:])
        log=(temp/"verify/main.log").read_text(errors="replace")
        for phrase in ("undefined references","LaTeX Warning: Reference","LaTeX Warning: Citation","Overfull \\hbox"):
            if phrase in log:
                print(next(line for line in log.splitlines() if phrase in line))
        shutil.copy2(temp/"verify/main.pdf",PAPER/"report.pdf")
        shutil.copy2(target,PAPER/target.name)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch-tex-assets", action="store_true", help="Allow Tectonic to fetch missing public typesetting assets")
    build(fetch_assets=parser.parse_args().fetch_tex_assets)
