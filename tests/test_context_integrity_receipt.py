"""Boundary guards exercised without a model, simulator or historical agent code."""
import pytest

from src.context_integrity import _preserve_last_receipt, render_receipt


def through_boundary(raw, steps, *, offset, due=(0,)):
    messages = [{"role": "assistant", "content": "recorded block"}]
    events = list(steps)
    native_result = object()
    def observe(world, downstream, journal, client, max_steps, **kwargs):
        assert downstream is messages and journal is events
        assert kwargs["initial_obs"] is raw
        return native_result
    result = _preserve_last_receipt(observe)(None, messages, events, None, 1,
        inject_after_list=None if due is None else list(due), initial_obs=raw, step_offset=offset)
    assert result is native_result
    return messages, events


def action(step, executed):
    return {"role": "assistant", "content": "historical action",
            "metadata": {"step": step, "has_code": executed, "replay": True, "judge_only": "hidden-test"}}


@pytest.mark.parametrize("raw", ["", "line\n", "Execution failed: rejected", "same output as an earlier action"])
def test_exact_native_envelope_and_journal(raw):
    # Repeated strings from distinct actual executions must each be delivered.
    before = [action(2, True)]
    messages, steps = through_boundary(raw, before, offset=2)
    assert messages[-1] == {"role": "user", "content": render_receipt(raw)}
    assert "hidden-test" not in repr(messages)
    assert steps[:-1] == before
    assert steps[-1] == {"role": "observation", "content": raw,
                         "metadata": {"step": 3, "source_action_step": 2, "receipt_at_update": True}}


@pytest.mark.parametrize(("raw", "steps", "offset"), [(None, [], 0), ("older output", [action(2, False)], 2)])
def test_no_receipt_without_an_executed_block(raw, steps, offset):
    messages, events = through_boundary(raw, steps, offset=offset)
    assert len(messages) == 1 and events == steps


def test_a_b_without_interruption_are_pass_through():
    messages, steps = through_boundary("ordinary", [], offset=0, due=None)
    assert len(messages) == 1 and not steps


@pytest.mark.parametrize(("raw", "steps", "offset", "due"), [
    ("unattributed", [], 0, (0,)), (None, [action(1, True)], 1, (0,)),
    ("response", [action(3, True)], 2, (0,)), ("response", [action(1, True)], 1, (0, 5))])
def test_refuses_missing_provenance_early_termination_or_other_design(raw, steps, offset, due):
    with pytest.raises(ValueError):
        through_boundary(raw, steps, offset=offset, due=due)
