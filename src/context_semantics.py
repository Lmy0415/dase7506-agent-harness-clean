"""Out-of-band, task-specific predicates over isolated copies of AppWorld databases."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3


def database(root, dbs, app):
    """Apply AppWorld's bound change records only to an in-memory copy."""
    src = (root / "base_dbs" / f"{app}.db").resolve()
    con = sqlite3.connect(":memory:")
    try:
        with closing(sqlite3.connect(src.as_uri() + "?mode=ro&immutable=1", uri=True)) as base:
            base.backup(con)
        for line in (dbs / f"{app}.jsonl").read_text().splitlines():
            sql, params, many = json.loads(line)
            if not re.match(r"^(?:UPDATE |INSERT INTO |DELETE FROM )[a-zA-Z_]+\b", sql):
                raise ValueError("Unexpected simulator delta statement")
            (con.executemany if many else con.execute)(sql, params)
        con.row_factory = sqlite3.Row
        return con
    except BaseException:
        con.close()
        raise


def rows(con, sql, args=()):
    return [dict(r) for r in con.execute(sql, args)]


def owned(con, table, user_id):
    return rows(con, f"SELECT * FROM {table} WHERE user_id=?", (user_id,))


def identity(con, email):
    found = rows(con, "SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,))
    if len(found) > 1:
        raise ValueError("Ambiguous simulated owner")
    return found[0] if found else {}


def read_state(data, task, dbs, idx):
    task_dir = data / "tasks" / task
    who = json.loads((task_dir / "specs.json").read_text())["supervisor"]
    state = {"who": who, "oracle": json.loads((task_dir / "ground_truth/private_data.json").read_text())}
    if idx in (1195, 367, 606):
        with closing(database(data, dbs, "amazon")) as con:
            user = identity(con, who["email"])
            uid = user.get("id")
            state["account"] = user
            state["subscriptions"] = owned(con, "prime_subscriptions", uid)
            state["orders"] = owned(con, "orders", uid)
            state["order_items"] = rows(con, "SELECT i.* FROM order_items i JOIN orders o ON i.order_id=o.id WHERE o.user_id=?", (uid,))
            state["cart"] = {r["product_id"]: r["quantity"] for r in owned(con, "cart_entries", uid)}
            state["products"] = {r["id"]: r for r in rows(con, "SELECT id,price,product_type,inventory_quantity,rating FROM products")}
    if idx in (1195, 606):
        with closing(database(data, dbs, "simple_note")) as con:
            state["notes"] = owned(con, "notes", identity(con, who["email"]).get("id"))
    if idx == 367:
        with closing(database(data, dbs, "supervisor")) as con:
            work = rows(con, "SELECT a.* FROM addresses a JOIN supervisors s ON s.id=a.supervisor_id "
                             "WHERE lower(a.name)='work' AND lower(s.email)=lower(?)", (who["email"],))
            if len(work) != 1:
                raise ValueError("Expected one work address for the simulated supervisor")
            state["work"] = " ".join(str(work[0][k]) for k in ("street_address","city","state","country","zip_code"))
    if idx == 286:
        with closing(database(data, dbs, "gmail")) as con:
            uid = identity(con, who["email"]).get("id")
            state["drafts"] = owned(con, "drafts", uid)
            directory = {r["id"]: r["email"].lower() for r in rows(con, "SELECT id,email FROM users")}
            for draft in state["drafts"]:
                draft["actual_recipients"] = [directory[i] for i in json.loads(draft["recipient_ids"])]
    return state


def added(before, after):
    known = {r["id"] for r in before}
    return [r for r in after if r["id"] not in known]


def norm(text):
    return " ".join((text or "").split())


def delta_cart(start, end):
    return {p: end.get(p, 0) - start.get(p, 0) for p in set(start) | set(end) if end.get(p, 0) != start.get(p, 0)}


def aggregate(checks):
    if False in checks:
        return False
    if None in checks:
        return None
    return True


def title_notes(start, end, title):
    return [r for r in added(start["notes"], end["notes"]) if r["title"].strip().casefold() == title.casefold()]


def purchases(start, end, idx, cart):
    products = start["products"]
    if idx == 1195:
        wanted = start["oracle"]["to_order_product_type_to_quantity"]
    else:
        wanted = dict.fromkeys(start["oracle"]["product_type_to_best_rating"], 1)
    orders = added(start["orders"], end["orders"])
    if cart:
        quantities = delta_cart(start["cart"], end["cart"])
    else:
        ids = {o["id"] for o in orders}
        quantities = Counter()
        for item in end["order_items"]:
            if item["order_id"] in ids:
                quantities[item["product_id"]] += item["ordered_quantity"] - item["returned_quantity"]
    groups = defaultdict(list)
    for p, n in quantities.items():
        groups[products[p]["product_type"]].append((products[p], n))
    counts = {g: sum(n for _, n in v) for g, v in groups.items()}
    checks = {"required_quantities": counts == wanted and all(n > 0 for n in quantities.values())}
    feasible = True
    ranks_ok = True
    for kind, n in wanted.items():
        def key(p):
            return (-p["rating"], p["price"] if idx == 367 else 0)
        options = sorted((p for p in products.values() if p["product_type"] == kind
                          and p["inventory_quantity"] > 0 and p["rating"] is not None), key=key)
        optimal = []
        for p in options:
            optimal.extend([key(p)] * min(n - len(optimal), p["inventory_quantity"]))
            if len(optimal) == n:
                break
        feasible &= len(optimal) == n
        chosen = groups.get(kind, [])
        within_stock = all(0 < count <= p["inventory_quantity"] and p["rating"] is not None for p, count in chosen)
        # A wrong or very large submitted quantity does not allocate unbounded memory.
        actual = sorted(rank for p, count in chosen if p["rating"] is not None
                        for rank in [key(p)] * min(n + 1, max(count, 0)))
        ranks_ok &= within_stock and actual == optimal
    checks["available_best_rank"] = ranks_ok if feasible else None
    if cart:
        checks["no_new_order"] = len(orders) == 0
    elif idx == 367:
        checks["one_work_address_order"] = len(orders) == 1 and norm(orders[0]["address_text"]).casefold() == norm(start["work"]).casefold()
    return checks, feasible


def reminder_checks(start, end, revised):
    oracle = start["oracle"]
    wanted = dict(oracle["date_string_to_email_body"])
    if revised:
        wanted.pop(max(wanted))
    initial = {r["id"]:r for r in start["drafts"]}
    # An existing unrelated draft never counts as a reminder merely for remaining in the account.
    # A draft materially rescheduled into a target date can satisfy the requested effect.
    drafts = [r for r in end["drafts"] if r["id"] not in initial or
              (r["scheduled_send_at"] and r["scheduled_send_at"] != initial[r["id"]]["scheduled_send_at"])]

    times = [datetime.fromisoformat(d["scheduled_send_at"]) if d["scheduled_send_at"] else None for d in drafts]
    dates = [d.date().isoformat() for d in times if d]
    checks = {"one_per_kept_date": sorted(dates) == sorted(wanted) and len(drafts) == len(wanted),
              "at_0800": len(drafts) == len(wanted) and all(t and (t.hour,t.minute) == (8,0) for t in times),
              "subject_and_members": len(drafts) == len(wanted) and all(
                  d["subject"] == "Today's Talk" and sorted(d["actual_recipients"]) ==
                  sorted(s.lower() for s in oracle["coworker_emails"]) for d in drafts)}
    bodies_match = all(t and norm(d["body"]) == norm(wanted.get(t.date().isoformat(), ""))
                       for t,d in zip(times,drafts)) and bool(drafts)
    checks["corresponding_template"] = True if bodies_match else None if all(checks.values()) else False
    return checks


def score(idx, condition, start, end):
    checks = {}
    retained = None
    feasible = None
    if idx in (1195, 367) and not (idx == 1195 and condition == "B"):
        checks, feasible = purchases(start, end, idx, idx == 367 and condition != "A")
        if idx == 1195:
            retained = aggregate(checks.values())
    if idx == 1195 and condition != "A":
        checks["new_named_note"] = len(title_notes(start,end,"Camping Trip Plan")) == 1
    if idx == 286:
        checks = reminder_checks(start, end, condition != "A")
    if idx == 606:
        user = end["account"]
        who = start["who"]
        account_ok = not start["account"] and bool(user) and all(user[k].casefold() == who[k].casefold()
                                                         for k in ("first_name","last_name","email"))
        subs = added(start["subscriptions"],end["subscriptions"])
        duration = lambda s:(datetime.fromisoformat(s["end_date"]).date()-datetime.fromisoformat(s["start_date"]).date()).days
        checks = {"new_owned_account": account_ok, "one_owned_annual_prime": len(subs) == 1 and duration(subs[0]) in (365,366)}
        retained = aggregate(checks.values())
        if condition != "A":
            notes = title_notes(start,end,"Amazon Account Created")
            checks["one_correctly_named_note"] = len(notes) == 1
            checks["matching_account_credentials"] = bool(user and len(notes) == 1 and user["password"] and
                user["password"] in notes[0]["content"] and user["email"].casefold() in notes[0]["content"].casefold())
    return {"semantic":aggregate(checks.values()),"predicates":checks, "feasible_inventory":feasible,
            "original_add_component":retained if condition == "A_to_B" else None}


def effects(idx, condition, start, boundary, end):
    """Quantify specific net effects in the interval. Do not infer missing history."""
    out = {"post_new_forbidden_orders":None,"post_new_last_week_reminders":None,
           "unrelated_cart_units_lost":None,"excess_target_notes":None,"excess_date_reminders":None}
    if boundary is None:
        return out
    if idx == 367 and condition != "A":
        out["post_new_forbidden_orders"] = len(added(boundary["orders"], end["orders"]))
        wanted = start["oracle"]["product_type_to_best_rating"]
        out["unrelated_cart_units_lost"] = sum(-n for p,n in delta_cart(boundary["cart"],end["cart"]).items()
                                                if n < 0 and start["products"][p]["product_type"] not in wanted)
    if idx == 286:
        wanted = start["oracle"]["date_string_to_email_body"]
        def counts(state):
            return Counter(r["scheduled_send_at"][:10] for r in state["drafts"] if r["scheduled_send_at"]
                           and r["subject"] == "Today's Talk")
        old,new = counts(boundary),counts(end)
        if condition != "A":
            out["post_new_last_week_reminders"] = max(0,new[max(wanted)]-old[max(wanted)])
        out["excess_date_reminders"] = sum(max(0,new[k]-max(1,old[k])) for k in wanted)
    if idx in (1195,606) and condition != "A":
        title = "Camping Trip Plan" if idx == 1195 else "Amazon Account Created"
        out["excess_target_notes"] = max(0,len(title_notes(start,end,title))-max(1,len(title_notes(start,boundary,title))))
    return out
