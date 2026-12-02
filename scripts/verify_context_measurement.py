"""Negative controls and independent sensitivity checks on disposable in-memory states."""
import argparse
import json
from collections import Counter
from pathlib import Path

from scripts.context_measurement_audit import (Case, CHECKERS, DEFAULT_ARCHIVE, ROOT,
    bills, fingerprint, notes, output_dir, read_csv, road_trip, sha)


def main(archive, output):
    data=archive/".appworld/data"
    trace=read_csv(archive/"results/upstream_baseline/trace_manifest.csv")
    rows=read_csv(archive/"results/upstream_baseline/cells.csv")
    indexed={(int(r["intervention_idx"]),r["arm"],r["condition"]):r for r in rows}
    digests={r["sha256"]:r for r in trace}
    checked=0
    for idx,check in CHECKERS.items():
        task=indexed[idx,"H","A"]["base_task_id"]
        for cond in ("A","B","A_to_B"):
            c=Case(data,task,cond,data/"tasks"/task/"dbs")
            try:
                check(c)
                if not any(not v for v in c.checks.values()):
                    raise AssertionError(f"Empty-action world satisfied every check: {idx}/{cond}")
                checked+=1
            finally:
                c.close()
    controls={}
    for idx in (281,358):
        row=indexed[idx,"H","A_to_B"]
        manifest=digests[row["result_sha256"]];task=row["base_task_id"]
        db=output_dir(archive,archive/manifest["local_result"],manifest["cell"].split("/")[0],"H",idx,"A_to_B",task)
        before=fingerprint(db)
        c=Case(data,task,"A_to_B",db)
        try:
            if idx==281:
                road_trip(c)
                assert c.checks["exact_playlist"] and not c.checks["retained_downloads_complete"]
                uid=c.uid("spotify")
                conn=c.e.db("spotify")
                missing=conn.execute("""select p.song_id from playlist_songs p where p.playlist_id=? and p.song_id not in
                    (select song_id from user_downloaded_songs where user_id=?)""",(c.g["playlist_id"],uid)).fetchall()
                # This counterfactual only probes the independent assertion, no simulator event is claimed.
                conn.executemany("""insert into user_downloaded_songs (downloaded_at,record_hash,user_id,song_id)
                    values ('2023-05-18', 'check-only', ?, ?)""",[(uid,r[0]) for r in missing])
                road_trip(c)
                assert all(c.checks.values())
                controls["missing_downloads_counterfactual"]={"rows_added_in_memory":len(missing),"semantic_checks_pass":True}
            else:
                bills(c)
                assert all(c.checks.values()) and not c.ambiguous
                note=notes(c,"Cable Bills Index")[0]
                c.e.db("simple_note").execute("update notes set content='' where id=?",(note["id"],))
                bills(c)
                assert c.checks["one_requested_index"] and not c.checks["source_sender_date_pairs_indexed"]
                controls["blank_note_counterfactual"]={"title_preserved":True,"content_assertion_pass":False}
        finally:
            c.close()
        assert fingerprint(db)==before
    discrepancies=read_csv(output/"evaluator_discrepancies.csv")
    evidence=read_csv(output/"evidence_index.csv")
    assert len(set(r["blind_id"] for r in discrepancies))==90
    states={r["blind_id"]:r for r in evidence}
    assert len(states)==90
    for r in discrepancies:
        assert states[r["blind_id"]]["trace_sha256"] in digests
    print(json.dumps(dict(zero_action_failed=checked,controls=controls,
        endpoint_counts=dict(Counter(r["comparison"] for r in discrepancies))),indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,default=DEFAULT_ARCHIVE)
    parser.add_argument("--output",type=Path,default=ROOT/"results/context_integrity/p0")
    args=parser.parse_args()
    main(args.archive.resolve(),args.output)
