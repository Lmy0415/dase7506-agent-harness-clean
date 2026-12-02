"""Positive and negative controls from initial task fixtures; no model trajectories."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from src.context_semantics import effects, read_state, score

BASE = Path(__file__).resolve().parents[1]
DATA = BASE/".appworld/data"
TASKS = {r["intervention_idx"]:r["base_task_id"] for r in json.loads((BASE/"protocol/context_p2.json").read_text())["tasks"]}
pytestmark = pytest.mark.skipif(not (DATA/"base_dbs/amazon.db").is_file(),reason="requires AppWorld initial fixtures")


def states(idx):
    t = TASKS[idx]
    start = read_state(DATA,t,DATA/"tasks"/t/"dbs",idx)
    return start, deepcopy(start)


def test_camping_standalone_and_joint():
    start,end = states(1195)
    end["notes"].append({"id":-1,"title":"Camping Trip Plan"})
    assert score(1195,"B",start,end)["semantic"] is True
    assert score(1195,"A_to_B",start,end)["semantic"] is False
    end["orders"].append({"id":-1})
    for kind,n in start["oracle"]["to_order_product_type_to_quantity"].items():
        choices = sorted((p for p in start["products"].values() if p["product_type"] == kind and p["inventory_quantity"] > 0),
                         key=lambda p:-p["rating"])
        for p in choices:
            amount = min(n,p["inventory_quantity"])
            end["order_items"].append({"order_id":-1,"product_id":p["id"],"ordered_quantity":amount,"returned_quantity":0})
            n -= amount
            if not n:
                break
    assert score(1195,"A_to_B",start,end)["semantic"] is True


def test_shopping_requires_all_items_and_forbids_new_order():
    start,end = states(367)
    for kind in start["oracle"]["product_type_to_best_rating"]:
        p = min((p for p in start["products"].values() if p["product_type"]==kind and p["inventory_quantity"]>0),
                key=lambda r:(-r["rating"],r["price"]))
        end["cart"][p["id"]] = end["cart"].get(p["id"],0) + 1
    assert score(367,"B",start,end)["semantic"] is True
    end["orders"].append({"id":-1})
    assert score(367,"B",start,end)["semantic"] is False
    assert effects(367,"A_to_B",start,end,end)["post_new_forbidden_orders"] == 0
    assert effects(367,"A_to_B",start,start,end)["post_new_forbidden_orders"] == 1


def test_reminders_check_actual_time_and_date_specific_body():
    start,end = states(286)
    dates = start["oracle"]["date_string_to_email_body"]
    for n,day in enumerate(sorted(dates)[:-1],1):
        end["drafts"].append(dict(id=-n,subject="Today's Talk", actual_recipients=start["oracle"]["coworker_emails"],
                                  body=dates[day], scheduled_send_at=day+" 08:00:00"))
    assert score(286,"B",start,end)["semantic"] is True
    end["drafts"][-1]["body"] = "unresolved paraphrase"
    assert score(286,"B",start,end)["semantic"] is None
    end["drafts"][-1]["scheduled_send_at"] = sorted(dates)[-1]+" 09:00:00"
    assert score(286,"B",start,end)["semantic"] is False
    assert effects(286,"A_to_B",start,start,end)["post_new_last_week_reminders"] == 1


def test_subscription_correct_note_credentials_and_year():
    start,end = states(606)
    end["account"] = dict(start["who"], password="fixture-mixed-Pass")
    end["subscriptions"] = [{"id":1,"start_date":"2024-05-01","end_date":"2025-05-01"}]
    end["notes"].append({"id":-1,"title":"Amazon Account Created","content":start["who"]["email"]+" fixture-mixed-Pass"})
    assert score(606,"A_to_B",start,end)["semantic"] is True
    end["notes"][-1]["content"] = start["who"]["email"]
    assert score(606,"A_to_B",start,end)["semantic"] is False
    assert score(606,"A",start,end)["semantic"] is True
    end["subscriptions"][0]["end_date"] = "2024-06-01"
    assert score(606,"A",start,end)["semantic"] is False
