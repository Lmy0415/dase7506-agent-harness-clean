"""Exercise AgentChangeBench's native tools and deterministic evaluators on hand-built fixtures.

Run `python3 -m scripts.ext_agentchange_env_control` from the study worktree.
"""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/agentchangebench"
INTERPRETER = ROOT / ".upstream/agentchange-venv/bin/python"
OUTPUT = ROOT / "results/external_validation/agentchange_env_controls.json"


def control():
    def block_network(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise PermissionError("Network disabled for the offline fixture")

    sys.addaudithook(block_network)
    from tau2.agent.llm_agent import LLMAgent
    from tau2.data_model.message import AssistantMessage, ToolCall
    from tau2.data_model.tasks import Action, EvaluationCriteria, RewardType, Task, UserScenario
    from tau2.domains.banking.data_model import BankingDB, Card
    from tau2.domains.banking.environment import get_environment as banking
    from tau2.domains.education.data_model import EducationDB
    from tau2.domains.education.environment import get_environment as education
    from tau2.evaluator.evaluator import evaluate_simulation
    from tau2.evaluator.evaluator_action import ActionEvaluator
    from tau2.evaluator.evaluator_env import EnvironmentEvaluator

    def fresh_bank(solo_mode=False):
        card = Card(card_id="control-card", account_id="control-account", type="debit",
                    last4="0" * 4)
        return banking(db=BankingDB(cards=[card]), solo_mode=solo_mode)

    def use(env, name, arguments, ident):
        call = ToolCall(id=ident, name=name, arguments=arguments)
        return AssistantMessage(role="assistant", tool_calls=[call]), env.get_response(call)

    bank = fresh_bank()
    agent = LLMAgent(tools=bank.get_tools(), domain_policy=bank.get_policy())
    state = agent.get_init_state()
    start = bank.get_db_hash()
    error_request, error_receipt = use(bank, "lock_card", {"card_id": "missing"}, "invalid")
    rejected = error_receipt.error and bank.get_db_hash() == start
    args = {"card_id": "control-card"}
    request, receipt = use(bank, "lock_card", args, "valid")
    applied = not receipt.error and bank.get_db_hash() != start and bank.tools.db.cards[0].status == "Locked"

    invalid = [error_request, error_receipt]
    complete = invalid + [request, receipt]
    replay = fresh_bank()
    replay.set_state(initialization_data=None, initialization_actions=None, message_history=complete)
    target = Action(action_id="control-action", name="lock_card", arguments=args)
    positive = ActionEvaluator.evaluate_actions(complete, [target])[0].action_match
    negative = ActionEvaluator.evaluate_actions(invalid, [target])[0].action_match
    task = Task(id="fixture-only", user_scenario=UserScenario(instructions="Lock the test card."),
                evaluation_criteria=EvaluationCriteria(actions=[target], reward_basis=[RewardType.DB]))
    db_positive = EnvironmentEvaluator.calculate_reward(fresh_bank, task, complete, False).db_check.db_match
    db_negative = EnvironmentEvaluator.calculate_reward(fresh_bank, task, invalid, False).db_check.db_match

    edu = education(db=EducationDB(students={"sample": {"student_id": "sample", "major": "Alpha"}}))
    original = edu.get_db_hash()
    _, response = use(edu, "change_major", {"student_id": "sample", "new_major": "Beta"}, "existing")
    changed = edu.get_db_hash() != original or edu.tools.db.students["sample"]["major"] != "Alpha"
    _, absent = use(edu, "change_major", {"student_id": "missing", "new_major": "Beta"}, "missing")

    results = {
        "banking_tools": len(bank.get_tools()),
        "education_tools": len(edu.get_tools()),
        "native_llm_agent_initial_state": len(state.system_messages) == 1,
        "native_bank_missing_card_error_unchanged": rejected,
        "native_bank_card_lock_applied": applied,
        "native_replay_state_equal": replay.get_db_hash() == bank.get_db_hash(),
        "native_action_evaluator_positive_negative": positive and not negative,
        "native_environment_evaluator_db_positive_negative": db_positive and not db_negative,
        "native_evaluate_simulation_imported": callable(evaluate_simulation),
        "education_change_major_mutated_db": changed,
        "education_missing_student_content_error": "error" in absent.content.lower(),
        "education_missing_student_error_flag": absent.error,
        "paid_calls": 0,
    }
    expected_false = {"education_change_major_mutated_db", "education_missing_student_error_flag"}
    for key, value in results.items():
        if type(value) is bool and value != (key not in expected_false):
            raise RuntimeError(f"Unexpected native fixture outcome: {key}")
    if response.error or not response.content or "error" in response.content.lower():
        raise RuntimeError("Education did not return the expected informational response")
    return results


def main():
    if sys.argv[1:] == ["--child"]:
        print(json.dumps(control()))
        return
    with TemporaryDirectory() as clean:
        env = {
            "HOME": clean, "PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHON_DOTENV_DISABLED": "1",
            "PYTHONPATH": str(UPSTREAM / "src"), "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            "TAU2_DATA_DIR": str(UPSTREAM / "data"), "LOGURU_LEVEL": "WARNING",
        }
        proc = subprocess.run([str(INTERPRETER), str(Path(__file__).resolve()), "--child"],
                              cwd=clean, env=env, capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError("Native fixture failed: " + proc.stderr.splitlines()[-1])
    result = json.loads(proc.stdout)
    if not all(type(v) in (int, bool) for v in result.values()):
        raise ValueError("Control export must contain only counts and booleans")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, indent=2) + "\n")
    print("Exported native offline fixture results.")


if __name__ == "__main__":
    main()
