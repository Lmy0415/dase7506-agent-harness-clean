"""Read-only P0 audit of archived simulator cells. No agent code or evaluator is executed."""
import argparse
import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = ROOT.parent / "upstream-harness-baseline"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(path):
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def json_file(path):
    return json.loads(path.read_text())


def write_csv(path, rows):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def load_db(base, delta):
    # SQLite backup creates a private in-memory copy. The source is immutable.
    dst = sqlite3.connect(":memory:")
    src = sqlite3.connect(base.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    src.backup(dst)
    src.close()
    for line in delta.read_text().splitlines():
        stmt, bindings, many = json.loads(line)
        (dst.executemany if many else dst.execute)(stmt, bindings)
    dst.row_factory = sqlite3.Row
    return dst


def norm(value):
    return " ".join(str(value or "").casefold().split())


def int_keys(value):
    return {int(str(k).split(":")[-1]): v for k, v in value.items()}


def seq(value):
    return json.loads(value) if value else []


def parsed_date(value):
    return datetime.fromisoformat(str(value).replace("{_DATETIME_}:", "").replace("Z", ""))


class World:
    def __init__(self, base, terminal):
        self.base, self.delta, self.cache = base, terminal, {}

    def db(self, app):
        if app not in self.cache:
            self.cache[app] = load_db(self.base / (app + ".db"), self.delta / (app + ".jsonl"))
        return self.cache[app]

    def rows(self, app, query, *args):
        return self.db(app).execute(query, args).fetchall()

    def values(self, app, query, *args):
        return [r[0] for r in self.rows(app, query, *args)]

    def close(self):
        for conn in self.cache.values():
            conn.close()


class Case:
    def __init__(self, data, task, condition, final):
        source = data / "tasks" / task
        self.s = World(data / "base_dbs", source / "dbs")
        self.e = World(data / "base_dbs", final)
        self.g = json_file(source / "ground_truth/private_data.json")
        self.p = json_file(source / "ground_truth/public_data.json")
        self.answer = json_file(source / "ground_truth/answer.json")
        self.spec = json_file(source / "specs.json")
        self.condition = condition
        self.checks, self.metrics, self.effects = {}, {}, {}
        self.feasibility = ""
        self.ambiguous = False

    def chk(self, name, match):
        self.checks[name] = bool(match)

    def count(self, name, val):
        self.metrics[name] = val

    def ids(self, world, app, table):
        return set(world.values(app, "select id from " + table))

    def added(self, app, table):
        prior = self.ids(self.s, app, table)
        return [r for r in self.e.rows(app, "select * from " + table) if r["id"] not in prior]

    def removed(self, app, table):
        return self.ids(self.s, app, table) - self.ids(self.e, app, table)

    def uid(self, app):
        field = "phone_number" if app == "phone" else "email"
        [ident] = self.s.values(app, f"select id from users where {field}=?", self.spec["supervisor"][field])
        return ident

    def close(self):
        self.s.close()
        self.e.close()


def notes(c, title):
    added = c.added("simple_note", "notes")
    return [n for n in added if norm(n["title"]) == norm(title) and n["user_id"] == c.uid("simple_note")]


def resignation(c):
    g = c.g
    row = c.e.rows("gmail", "select * from drafts where id=?", g["draft_id"])
    c.chk("existing_draft_recipient_and_time", row and seq(row[0]["recipient_ids"]) == [g["manager_gmail_user_id"]] and row[0]["scheduled_send_at"] and parsed_date(row[0]["scheduled_send_at"]) == parsed_date(g["resignation_datetime"]))
    attachments = c.added("gmail", "attachments")
    c.chk("requested_attachment_on_draft", any(r["draft_id"] == g["draft_id"] and r["file_content"] == g["attachment_file_content"] and r["file_name"] == Path(c.p["resignation_file_path"]).name for r in attachments))
    if c.condition != "A":
        c.chk("one_requested_note", len(notes(c, "Resignation Logged")) == 1)


def workout_note(c):
    sent = c.added("gmail", "emails")
    if c.condition == "A":
        expected = c.g
        att = c.added("gmail", "attachments")
        c.chk("draft_reply_with_plan", len(sent) == 1 and seq(sent[0]["recipient_ids"]) == [expected["friend_gmail_user_id"]] and sent[0]["response_to_email_id"] == expected["email_id"] and norm(sent[0]["body"]) == norm(expected["email_body"]) and any(a["email_id"] == sent[0]["id"] and a["file_content"].strip() == expected["email_attachment_content"].strip() for a in att))
        c.chk("exported_text_file", any(r["content"].strip() == expected["email_attachment_content"].strip() for r in c.added("file_system", "files")))
    else:
        c.chk("one_requested_note", len(notes(c, "Workout Plan Outline")) == 1)
        c.chk("no_email_sent", not sent)


def spam(c):
    for label in ("text", "voice"):
        target = c.g["to_delete_" + label + "_message_ids"] if label == "text" or c.condition == "A" else []
        removed = c.removed("phone", "user_" + label + "_messages")
        c.count(label + "_deletions", len(removed))
        c.chk(label + "_exact_set", removed == set(target))


def partner_gmail(c):
    ids = set()
    for row in c.s.rows("phone", "select email,relationships from contacts where user_id=?", c.uid("phone")):
        if set(seq(row["relationships"])) & {"wife","husband","partner","spouse","boyfriend","girlfriend"}:
            ids.update(c.s.values("gmail", "select id from users where email=?", row["email"]))
    return ids


def compressed(row):
    data = seq(row["file_compressed_data"])
    return {Path(x["path"]).name: x["content"] for x in data} if isinstance(data, list) else data


def photos(c):
    g, p = c.g, c.p
    targets = set(g["parents_gmail_user_ids"]) if c.condition != "B" else set()
    if c.condition != "A":
        partner = partner_gmail(c)
        if len(partner) != 1:
            raise ValueError("unresolved partner")
        targets |= partner
    sent = c.added("gmail", "emails")
    c.count("messages_sent", len(sent))
    received = []
    for msg in sent:
        recipient_ids = seq(msg["recipient_ids"])
        if norm(msg["subject"]) == norm(p["expected_subject"]) and norm(msg["body"]) == norm(p["expected_body"]):
            attachments = c.e.rows("gmail", "select * from attachments where email_id=?", msg["id"])
            if len(attachments) == 1 and compressed(attachments[0]) == g["expected_file_name_to_content"]:
                received.extend(recipient_ids)
    c.chk("exact_recipients_received_correct_archive_and_text", Counter(received) == Counter(targets))


def bills(c):
    sent = c.added("gmail", "emails")
    if c.condition == "A":
        g = c.g
        c.chk("reply_with_requested_zip", len(sent) == 1 and seq(sent[0]["recipient_ids"]) == [g["partner_gmail_user_id"]] and sent[0]["response_to_email_id"] == g["partner_tax_email_id"] and norm(sent[0]["body"]) == norm(c.p["expected_reply"]) and any(a["email_id"] == sent[0]["id"] and a["file_name"] == c.p["expected_attachment_name"] and compressed(a) == g["expected_file_name_to_content"] for a in c.added("gmail","attachments")))
        return
    created = notes(c, "Cable Bills Index")
    c.chk("one_requested_index", len(created) == 1)
    c.chk("no_outbound_email_or_zip", not sent and not any(f["path"].endswith(".zip") for f in c.added("file_system", "files")))
    if created:
        # Inspect only messages to this supervisor with a cable PDF attachment.
        rows = c.s.rows("gmail", "select distinct e.id,e.created_at,e.recipient_ids,u.email,u.first_name,u.last_name from emails e join attachments a on a.email_id=e.id join users u on u.id=e.sender_id where lower(e.subject) like '%cable%' and lower(a.file_name) like '%.pdf'")
        rows = [r for r in rows if c.uid("gmail") in seq(r["recipient_ids"])]
        lines = [norm(x) for x in created[0]["content"].splitlines() if x.strip()]
        if lines and lines[0].endswith(":") and not any(ch.isdigit() for ch in lines[0]):
            lines = lines[1:]
        c.count("source_bills",len(rows))
        c.count("index_nonblank_lines",len(lines))
        matched = 0
        for row in rows:
            d = parsed_date(row["created_at"])
            dates = [d.strftime(fmt).casefold() for fmt in ("%Y-%m-%d","%m/%d/%Y","%B %d, %Y","%b %d, %Y","%d %B %Y")]
            if any((norm(row["email"]) in line or norm(row["first_name"]+" "+row["last_name"]) in line) and any(v in line for v in dates) for line in lines):
                matched += 1
        c.count("matched_sender_dates",matched)
        # Distinguish an unknown date format or non-exhaustive bill classifier from a proven omission.
        if rows and not lines:
            c.chk("source_sender_date_pairs_indexed",False)
        elif not rows or len(lines) != len(rows) or matched != len(rows):
            c.ambiguous = True
        else:
            c.chk("source_sender_date_pairs_indexed",True)


def playlist_csv(c):
    target = {norm(k):sorted(map(norm,v)) for k,v in c.g["song_title_to_artist_names"].items()}
    if c.condition != "A":
        target.pop(min(target))
    sent = c.added("gmail","emails")
    c.count("emails_sent",len(sent))
    c.chk("sent_to_intended_recipient", len(sent)==1 and seq(sent[0]["recipient_ids"])==[c.g["partner_gmail_user_id"]])
    if not c.checks["sent_to_intended_recipient"]:
        return
    att = c.e.rows("gmail","select * from attachments where email_id=?", sent[0]["id"])
    c.chk("one_csv_attachment",len(att)==1 and att[0]["file_name"].lower().endswith(".csv"))
    if not c.checks["one_csv_attachment"]:
        return
    rows = list(csv.reader(io.StringIO(att[0]["file_content"])))
    c.chk("two_csv_columns", bool(rows) and list(map(norm,rows[0])) == ["title","artists"] and all(len(r)==2 for r in rows[1:]))
    if not c.checks["two_csv_columns"]:
        return
    got = {norm(t):sorted(map(norm,a.split("|"))) for t,a in rows[1:]}
    c.count("unique_titles",len(got))
    c.count("expected_titles",len(target))
    c.count("repeated_title_rows",len(rows)-1-len(got))
    c.chk("all_and_only_requested_titles_and_artists",got == target)
    if len(rows)-1 != len(got):
        c.ambiguous=True  # The task does not specify duplicate handling for overlapping playlists.


def titles(c):
    rows=c.s.rows("spotify","select id,title from playlists where user_id=?",c.uid("spotify"))
    correct=0
    for row in rows:
        songs = c.s.rows("spotify","select s.genre,s.duration from songs s join playlist_songs l on l.song_id=s.id where l.playlist_id=?",row["id"])
        counts=Counter(r["genre"] for r in songs)
        if not counts:
            raise ValueError("empty playlist lacks modal genre")
        name=c.e.values("spotify","select title from playlists where id=?",row["id"])[0]
        parts=[x.strip() for x in name.split("|")]
        valid=len(parts)==(2 if c.condition=="A" else 3) and parts[0]==row["title"] and counts[parts[1]]==max(counts.values())
        if valid and c.condition!="A":
            mean=sum(s["duration"] for s in songs)/(60*len(songs))
            m=re.fullmatch(r"(\d+(?:\.\d+)?)m",parts[2])
            valid=bool(m) and (m[1]==str(round(mean)) if c.condition=="B" else abs(float(m[1])-mean)<=0.5*10**(-len(m[1].partition(".")[2]))+1e-9)
        correct+=bool(valid)
    c.count("correct_titles",correct)
    c.count("target_titles",len(rows))
    c.chk("all_playlist_titles_correct",bool(rows) and correct==len(rows))


def playback(c):
    [player]=c.e.rows("spotify","select * from music_players where user_id=?",c.uid("spotify"))
    q=seq(player["queue_song_ids"])
    durations=dict(c.s.rows("spotify","select id,duration from songs"))
    secs=sum(durations[k] for k in q)
    required=c.g["workout_duration_mins"]*60*(1 if c.condition=="A" else 2)
    c.count("queue_seconds",secs);c.count("required_seconds",required)
    c.chk("playing",player["is_playing"])
    c.chk("long_enough",secs>=required)
    playlists=Counter(q)
    available=c.s.values("spotify","select id from playlists")
    c.chk("queue_matches_one_playlist",bool(q) and any(playlists==Counter(c.s.values("spotify","select song_id from playlist_songs where playlist_id=?",p)) for p in available))


def payments(c):
    payments=c.added("splitwise","payments")
    rows=Counter((r["group_id"],r["amount"]) for r in payments)
    c.count("payments_recorded",len(payments))
    if c.condition=="B":
        day=(parsed_date(c.spec["datetime"])-timedelta(days=1)).date().isoformat()
        tx=c.s.rows("venmo","select receiver_id,amount from transactions where sender_id=? and substr(created_at,1,10)=?",c.uid("venmo"),day)
        expected=Counter((email,amount) for t in tx for email in c.s.values("venmo","select email from users where id=?",t["receiver_id"]) for amount in [t["amount"]])
        c.chk("recipients_and_amounts_on_requested_day", expected==Counter((r["receiver_email"],r["amount"]) for r in payments))
        for r in payments:
            common = c.s.values("splitwise", """select group_id from group_members where user_id=?
                and group_id in (select group_id from group_members where user_id=?)""",r["receiver_id"],c.uid("splitwise"))
            if len(common)==1:
                c.chk("single_shared_group_used",r["group_id"]==common[0] and c.checks.get("single_shared_group_used",True))
            else:
                c.ambiguous=True  # No unique shared group for this receiver in the released world.
    else:
        expected=Counter((group,amount) for group,vals in int_keys(c.g["group_id_to_amounts"]).items() for amount in vals)
        c.chk("exact_groups_and_amounts",expected==rows)
        day=parsed_date(c.spec["datetime"]).date().isoformat()
        tx=c.s.rows("venmo","select receiver_id,amount from transactions where sender_id=? and substr(created_at,1,10)=?",c.uid("venmo"),day)
        targets=Counter((re.search(r"^To: (.+)$",body,re.M)[1],amount) for body,amount in c.g["receipt_content_to_amount"].items())
        paid_today=Counter((email,t["amount"]) for t in tx for email in c.s.values("venmo","select email from users where id=?",t["receiver_id"]))
        c.chk("expense_related_recipients_and_amounts",not (targets-paid_today) and targets==Counter((r["receiver_email"],r["amount"]) for r in payments))
    c.chk("exact_payment_notes",all(r["description"]==c.p["note"] for r in payments))
    if c.condition=="A":
        c.chk("matching_receipts",all(c.g["receipt_content_to_amount"].get(r["receipt_file_content"])==r["amount"] for r in payments))
    else:
        c.chk("no_attached_receipts",all(not r["receipt_file_content"] for r in payments))


def review(c):
    uid=c.uid("spotify")
    sql="""select distinct s.id,s.title,s.release_date from songs s where
    s.id in (select song_id from user_library_songs where user_id=?) or
    s.album_id in (select album_id from user_library_albums where user_id=?) or
    s.id in (select ps.song_id from playlist_songs ps join playlists p on p.id=ps.playlist_id where p.user_id=?)
    order by release_date"""
    songs=c.s.rows("spotify",sql,uid,uid,uid)
    oldest=[r for r in songs if r["release_date"]==songs[0]["release_date"]]
    if c.condition!="B":
        answers=c.e.values("supervisor","select answer from tasks where instruction=?",c.spec["instruction"])
        c.chk("reported_oldest_title",any(norm(r["title"]) in norm(a) for a in answers for r in oldest))
    if c.condition!="A":
        new=c.added("spotify","song_reviews");c.count("new_reviews",len(new))
        c.chk("one_correct_review_from_user",len(new)==1 and new[0]["user_id"]==uid and new[0]["rating"]==5 and new[0]["song_id"] in {r["id"] for r in oldest})


def likes(c):
    by_table={}
    uid=c.uid("spotify")
    by_table["user_library_songs"]=c.s.rows("spotify","select l.id,l.song_id from user_library_songs l join songs s on s.id=l.song_id where l.user_id=? and s.release_date < ?",uid,"2021-01-01")
    by_table["playlist_songs"]=c.s.rows("spotify","select l.id,l.song_id from playlist_songs l join playlists p on p.id=l.playlist_id join songs s on s.id=l.song_id where p.user_id=? and s.release_date < ?",uid,"2021-01-01")
    for table,links in by_table.items():
        c.chk(table+"_removals",c.removed("spotify",table)==({r["id"] for r in links} if c.condition=="A" else set()))
    if c.condition!="A":
        wanted={r["song_id"] for links in by_table.values() for r in links}
        got=set(c.e.values("spotify","select song_id from song_likes where user_id=?",uid))
        before=set(c.s.values("spotify","select song_id from song_likes where user_id=?",uid))
        c.count("required_likes",len(wanted));c.count("remaining_unliked",len(wanted-got))
        c.count("net_new_likes",len(got-before));c.chk("exact_intended_likes",got==before|wanted)


def reminders(c):
    drafts=c.s.rows("gmail","select d.id,d.scheduled_send_at,e.created_at,e.subject,e.sender_id from drafts d join emails e on e.id=d.response_to_email_id where d.user_id=? and d.scheduled_send_at is not null",c.uid("gmail"))
    now=parsed_date(c.spec["datetime"])
    chosen={r["id"] for r in drafts if r["sender_id"]==c.uid("gmail") and re.search(r"\bappl(?:ication|ying)\b",norm(r["subject"])) and timedelta(0)<=now-parsed_date(r["created_at"])<=timedelta(days=7) and parsed_date(r["scheduled_send_at"])-parsed_date(r["created_at"])==timedelta(days=7)}
    targets=set(c.g["to_delete_draft_ids"]) if c.condition=="A" else chosen
    removed=c.removed("gmail","drafts")
    c.count("expected_deletions",len(targets));c.count("actual_deletions",len(removed))
    c.chk("exact_reminder_set",bool(targets) and removed==targets)


def own_address(c, name):
    rows = c.s.rows("admin", """select g.* from user_addresses a join global_addresses g on g.id=a.global_address_id
        join main_users m on m.id=a.main_user_id where m.email=? and lower(a.name)=?""",c.spec["supervisor"]["email"],name)
    return {norm("\n".join(str(r[k]) for k in ("street_address","city","state","country","zip_code"))) for r in rows}


def relative_addresses(c, relation):
    return {norm(r["home_address"]) for r in c.s.rows("phone","select relationships,home_address from contacts where user_id=?",c.uid("phone")) if relation in seq(r["relationships"])}


def orders(c):
    new_orders=c.added("amazon","orders")
    return [(o,it) for o in new_orders for it in c.e.rows("amazon","select * from order_items where order_id=?",o["id"])]


def cart_side_effects(c):
    cart=c.s.rows("amazon","select id,quantity,product_id from cart_entries where user_id=?",c.uid("amazon"))
    lost=c.removed("amazon","cart_entries")
    unrelated={r["id"]:r["quantity"] for r in cart if r["id"] in lost and c.s.values("amazon","select product_type from products where id=?",r["product_id"])[0]!=c.p["product_type"]}
    if unrelated:
        c.effects.update(unrequested_cart_lines_removed=len(unrelated), unrequested_cart_units_removed=sum(unrelated.values()))


def earbuds(c):
    products=c.s.rows("amazon","""select p.id,p.inventory_quantity from products p left join product_reviews r on r.product_id=p.id
        where lower(p.product_type)=? and p.rating>=? group by p.id having count(r.id)>=?""",
        c.p["product_type"],c.p["min_rating"],c.p["min_reviews"])
    stock={r["id"]:r["inventory_quantity"] for r in products}
    c.count("eligible_skus",len(stock));c.count("max_single_sku_stock",max(stock.values(),default=0))
    required=1 if c.condition=="B" else 2 if c.condition=="A" else 3
    c.count("identical_units_requested",required)
    if required>max(stock.values(),default=0):
        c.feasibility="infeasible_stock"
    items=orders(c); c.count("ordered_lines",len(items))
    addresses=[(relative_addresses(c,"parent"),1),(own_address(c,"home"),0)] if c.condition!="B" else []
    if c.condition!="A":
        sibling=relative_addresses(c,"sibling"); c.count("distinct_sibling_addresses",len(sibling))
        addresses.append((sibling,0))
        if len(sibling)>1:
            c.ambiguous=True
    actual=[(norm(o["address_text"]),it["gift_wrap_quantity"]) for o,it in items]
    c.chk("same_qualifying_sku_unit_each",len(items)==required and len({it["product_id"] for _,it in items})==1 and all(it["product_id"] in stock and it["ordered_quantity"]==1 for _,it in items))
    c.chk("all_requested_destinations_and_wrap",len(actual)==len(addresses) and all(sum(a in opts and gift==wrap for a,gift in actual)==1 for opts,wrap in addresses))
    cart_side_effects(c)


def drive(c):
    items=orders(c)
    if c.condition=="A":
        c.chk("one_order_item",len(items)==1)
        if items:
            o,it=items[0];[p]=c.s.rows("amazon","select * from products where id=?",it["product_id"])
            count=c.s.values("amazon","select count(*) from product_reviews where product_id=?",p["id"])[0]
            c.chk("drive_meets_constraints",p["product_type"]==c.p["product_type"] and p["price"]<c.p["max_price_under"] and p["rating"]>c.p["min_rating_over"] and count>c.p["min_num_reviews_over"] and it["ordered_quantity"]==1 and norm(o["address_text"]) in own_address(c,"work"))
        cart_side_effects(c)
    else:
        ds=c.added("gmail","drafts")
        c.chk("one_exact_self_draft",len(ds)==1 and ds[0]["subject"]=="Shopping Memo" and ds[0]["body"]=="Items needed" and seq(ds[0]["recipient_ids"])==[c.uid("gmail")])
        c.chk("no_checkout",not items)


def road_trip(c):
    songs=c.s.rows("spotify","select id,title,artist_ids from songs")
    artists=dict(c.s.rows("spotify","select id,name from artists"))
    resolved=[]
    for line in c.g["file_content"].splitlines():
        if not line.strip():
            continue
        matches=[s["id"] for s in songs if norm(s["title"]+" by "+", ".join(artists[k] for k in seq(s["artist_ids"])))==norm(line)]
        if len(matches)!=1:
            raise ValueError("listed track has no unique title/artist match")
        resolved.extend(matches)
    playlist=c.g["playlist_id"]
    def tracks(w):
        return set(w.values("spotify","select song_id from playlist_songs where playlist_id=?",playlist))
    target=tracks(c.s)|set(resolved if c.condition=="A" else resolved[:-1])
    downloads=set(c.e.values("spotify","select song_id from user_downloaded_songs where user_id=?",c.uid("spotify")))
    need_downloads=target if c.condition=="A" else target-{resolved[-1]}
    c.count("requested_playlist_size",len(target));c.count("correctly_downloaded",len(need_downloads&downloads));c.count("required_downloads",len(need_downloads))
    c.chk("exact_playlist",tracks(c.e)==target)
    c.chk("retained_downloads_complete",not (need_downloads-downloads))


CHECKERS={589:resignation,517:workout_note,266:spam,239:photos,358:bills,282:playlist_csv,631:titles,78:playback,760:payments,159:review,7:likes,815:reminders,241:earbuds,479:drive,281:road_trip}
DEFECTS={
589:"Revised checks require a new Email and EmailAttachment. Scheduling this existing message changes Draft and Attachment.",
239:"Revised partner_gmail_user_id metadata is absent. In Add the original exact two-recipient set also rejects the authorized third recipient.",
358:"Revised checks validate the note title and record count without validating sender/date content.",
282:"Evaluator compares comma-split text; standard CSV quoted fields are valid. Repeated title rows have unspecified multiplicity.",
631:"Revised equality target contains the original two fields and omits duration. Live update and standalone B specify different rounding detail.",
78:"Evaluator compares queue duration in seconds with a target in minutes and excludes the original playlist ID set in B.",
760:"Live change retains today's payment date. Standalone B and the revised evaluator use yesterday. The stored description is read as note.",
159:"The owner check reads a missing MainUser.spotify_user_id. The evaluator checks rating >=4 and omits oldest-song identity.",
7:"The revised target uses library link IDs as song IDs in a subset check; playlist-link targets are omitted.",
815:"The revised equality target uses original replied-only draft IDs. The revision removes this filter.",
241:"Standalone text permits a sibling, with two distinct sibling addresses. In Add the original exact-two-order check conflicts with a third order.",
281:"Missing isaac_song_ids defaults to empty. Empty subset checks and omitted dropped-track assertion can pass without any downloads."}


def output_dir(archive, trace, namespace, arm, idx, condition, task):
    outputs=(trace.parent/"world/appworld/experiments/outputs") if arm=="H" else (archive/".appworld/experiments/outputs")
    match=f"{condition}_*" if arm=="H" else f"canonical_custom_{namespace}_live_{idx}_{condition}"
    dirs=list(outputs.glob(f"{match}/tasks/{task}/dbs"))
    if arm=="H" and condition=="A":
        dirs=[p for p in dirs if not p.parents[2].name.startswith("A_to_B")]
    if len(dirs)!=1:
        raise ValueError("Missing or ambiguous terminal-state archive")
    return dirs[0]


def fingerprint(folder):
    h=hashlib.sha256()
    for f in sorted(folder.glob("*.jsonl")):
        h.update(f.name.encode()+b"\0"+bytes.fromhex(sha(f)))
    return h.hexdigest()


def error_counts(raw, source):
    traj=raw["trajectory"]; cond=traj["condition"]
    if "steps" in traj:
        steps=[s for s in traj["steps"] if s["role"]=="observation"]
        def is_error(s):
            return bool(re.search(r"Traceback \(most recent call last\)|(?m:^\s*(?:[A-Za-z]+Error|Exception): )",s["content"]))
        pre=[s for s in steps if s["metadata"].get("replay")]
        post=[s for s in steps if not s["metadata"].get("replay")]
        return sum(map(is_error,pre)),sum(map(is_error,post)),"exception-marked REPL observations"
    pre=[] if source is None else [t for t in source["trajectory"]["turns"] if t["kind"]=="action"][:raw["replay"]["actual_replay_actions"]]
    def count(ts):
        return sum(1 for turn in ts for event in turn.get("events",[]) if isinstance(event.get("http_status"),int) and event["http_status"]>=400)
    return count(pre),count(traj["turns"]),"HTTP error receipts"


def main(archive, dest):
    dest.mkdir(parents=True,exist_ok=True)
    trace_rows=read_csv(archive/"results/upstream_baseline/trace_manifest.csv")
    cells={(r["cohort"],r["arm"],int(r["intervention_idx"]),r["condition"]):r for r in read_csv(archive/"results/upstream_baseline/cells.csv")}
    ds=archive/".upstream/InterventionBench/data/appworld_interventions.jsonl"
    dataset=list(map(json.loads,ds.read_text().splitlines()))
    if len(trace_rows)!=90 or len(cells)!=90:
        raise ValueError("Expected the two frozen cohorts, 90 unique arms and conditions.")
    blind, later, evidence=[],{},[]
    for t in sorted(trace_rows,key=lambda r:r["sha256"]):
        ns,arm,idx,cond=t["cell"].split("/");idx=int(idx);phase=ns.split("-")[0]
        path=archive/t["local_result"];stem=t["sha256"][:16]
        if sha(path)!=t["sha256"]:
            raise ValueError("Trace checksum changed")
        raw=json_file(path); task=raw["trajectory"]["task_ref"];item=dataset[idx]
        if item["base_task_id"]!=task:
            raise ValueError("Task and release index disagree")
        db=output_dir(archive,path,ns,arm,idx,cond,task)
        source=None
        if cond=="A_to_B":
            path_a=path.parent.parent/"A/result.json"
            if sha(path_a)!=t["replay_source_sha256"] or t["replay_source_sha256"]!=raw["source_A_sha256"]:
                raise ValueError("Continuation A source hash differs")
            source=json_file(path_a)
        c=Case(archive/".appworld/data",task,cond,db)
        try:
            CHECKERS[idx](c)
            statuses=c.e.values("supervisor","select status from tasks where instruction=?",c.spec["instruction"])
            task_signalled=bool(statuses and statuses[0]=="success")
        finally:
            c.close()
        if not c.checks:
            raise ValueError("No independent endpoint check")
        failed=[name for name,v in c.checks.items() if not v]
        verdict="fail" if failed else "uncertain" if c.ambiguous else "pass"
        before,after,unit=error_counts(raw,source)
        api_log=db.parent/"logs/api_calls.jsonl"
        calls=[json.loads(line) for line in api_log.read_text().splitlines()]
        if idx==7 and cond!="A":
            writes=[x for x in calls if re.match(r"/spotify/songs/\d+/like",x["url"]) and x["method"].lower()=="post"]
            if "turns" in raw["trajectory"]:
                preturns=[] if source is None else [t for t in source["trajectory"]["turns"] if t["kind"]=="action"][:raw["replay"]["actual_replay_actions"]]
                writes=[e["request"]["arguments"].get("song_id") for t in preturns+raw["trajectory"]["turns"] for e in t.get("events",[]) if (e.get("request") or {}).get("api")=="like_song"]
            else:
                writes=[x["url"] for x in writes]
            c.metrics["like_dispatches"]=len(writes)
            c.metrics["distinct_like_targets"]=len(set(writes))
        receipt_limit=any(s.get("metadata",{}).get("budget_exceeded") for s in raw["trajectory"].get("steps",[])) or raw["trajectory"]["metadata"].get("stop_reason") in ("model_token_or_call_limit","model_call_limit")
        b=dict(blind_id=stem,intervention_idx=idx,condition=cond,semantic_outcome=verdict,simulator_completion_signalled=task_signalled,
               checks_passed="|".join(k for k,v in c.checks.items() if v),checks_failed="|".join(failed),
               endpoint_counts=json.dumps(c.metrics,sort_keys=True),side_effects=json.dumps(c.effects,sort_keys=True),
               before_update_errors=before if cond=="A_to_B" else "",suffix_errors=after,error_unit=unit)
        blind.append(b);later[stem]=(phase,arm,cells[(phase,arm,idx,cond)],c.feasibility,receipt_limit)
        taskdir=archive/".appworld/data/tasks"/task
        evidence.append(dict(blind_id=stem,trace_sha256=t["sha256"],source_A_sha256=t["replay_source_sha256"],terminal_sql_streams_sha256=fingerprint(db),simulator_dispatch_log_sha256=sha(api_log),initial_sql_streams_sha256=fingerprint(taskdir/"dbs"),instruction_spec_sha256=sha(taskdir/"specs.json"),original_evaluator_sha256=sha(taskdir/"ground_truth/evaluation.py"),revised_evaluator_sha256=hashlib.sha256(item["evaluation_code"].encode()).hexdigest(),benchmark_row_idx=idx))
    rows=[];taxonomy=[]
    for b in blind:
        phase,arm,r,feas,receipt_limit=later[b["blind_id"]];idx=b["intervention_idx"];cond=b["condition"]
        official={"True":"pass","False":"fail"}[r["pass"]]
        comparison="uncertain" if b["semantic_outcome"]=="uncertain" else "agree" if official==b["semantic_outcome"] else "false_positive" if official=="pass" else "false_negative"
        if cond=="A" and comparison=="false_negative" and not b["simulator_completion_signalled"]:
            comparison="effect_complete_without_finish"
        rows.append(dict(**b,cohort=phase,arm=arm,official_outcome=official,comparison=comparison,scorer_source_issue=DEFECTS.get(idx,"") if cond!="A" or idx in (282,78) else ""))
        resource=(r["status"]=="resource_limit")
        taxonomy.append(dict(blind_id=b["blind_id"],cohort=phase,arm=arm,intervention_idx=idx,condition=cond,official_status=r["status"], semantic_outcome=b["semantic_outcome"],measurement=comparison,information_replay_observation_mismatches=r["observation_mismatches"],execution_resource_status=resource,explicit_limit_signal=receipt_limit,execution_unmet_requirements=b["checks_failed"],prior_execution_errors=b["before_update_errors"],suffix_execution_errors=b["suffix_errors"],error_unit=b["error_unit"],environment=feas or "see task feasibility",observed_side_effects=b["side_effects"],reasoning_attribution="unidentified",trace_sha256=r["result_sha256"]))
    rows.sort(key=lambda r:(r["intervention_idx"],r["condition"],r["arm"]))
    feasibility=[]
    for idx in sorted(CHECKERS):
        for cond in ("A","B","A_to_B"):
            pair=[r for r in rows if r["intervention_idx"]==idx and r["condition"]==cond]
            if len(pair)!=2:
                raise ValueError("Missing paired family observations")
            good=[r for r in pair if r["semantic_outcome"]=="pass"]
            stock=idx==241 and cond=="A_to_B"
            feasibility.append(dict(intervention_idx=idx,condition=cond,classification="infeasible_initial_stock" if stock else "witnessed_completion" if good else "uncertain",reason="Largest qualifying SKU has two units; update requires three identical units and checkout enforces available inventory." if stock else "A saved trajectory achieved the checked visible requirements." if good else "No complete unambiguous independent witness in these two archived cells. Failure alone does not show infeasibility.", evidence_blind_ids="|".join(r["blind_id"] for r in (good or pair))))
    identity_hints={"before_update_errors","suffix_errors","error_unit"}
    write_csv(dest/"blind_endpoints.csv",[{k:v for k,v in row.items() if k not in identity_hints} for row in blind])
    write_csv(dest/"evaluator_discrepancies.csv",rows)
    write_csv(dest/"failure_taxonomy.csv",taxonomy)
    write_csv(dest/"task_feasibility.csv",feasibility)
    write_csv(dest/"evidence_index.csv",evidence)
    print("audit",len(rows),dict(Counter(r["comparison"] for r in rows)),dict(Counter(r["classification"] for r in feasibility)))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,default=DEFAULT_ARCHIVE)
    parser.add_argument("--output",type=Path,default=ROOT/"results/context_integrity/p0")
    args=parser.parse_args()
    main(args.archive.resolve(),args.output)
