"""Verify the complete study register, trace identities, frozen bytes and paired summaries."""
import csv
from hashlib import sha256
import json
from pathlib import Path

from scripts.context_results import OUT, from_public
from scripts.context_run import RAW, ROOT, read


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def verify():
    for name in ("runtime","semantic","receipt"):
        frozen=read(ROOT/f"protocol/context_{name}_freeze.json")["sha256"]
        for member, expected in frozen.items():
            if checksum(ROOT/member)!=expected:
                raise ValueError(f"{name} frozen input mismatch: {member}")
    if read(OUT/"paired.json")!=from_public():
        raise ValueError("Public cell table disagrees with the paired statistics")
    rows=list(csv.DictReader((OUT/"cells.csv").open()))
    counts={}
    traces=0
    verified_pairs=0
    replies=0
    for row in rows:
        stage=row["stage"]
        counts[stage]=counts.get(stage,0)+1
        phase="p1" if stage=="p1" else "p2"
        namespace=f"{phase}-{checksum(ROOT/f'protocol/context_{phase}.json')[:12]}"
        family=RAW/"live"/namespace/row["intervention_idx"]
        directory=family/row["arm"]/row["condition"]
        record=directory/"result.json"
        if row["status"]=="pending" or checksum(record)!=row["result_sha256"]:
            raise ValueError(f"Incomplete or changed cell: {row['intervention_idx']}/{row['arm']}")
        data=read(record)
        if data.get("trajectory"):
            traces+=1
            requests=sorted((directory/"turns").glob("*.request.json"))
            actual_replies=sorted((directory/"turns").glob("*.reply.json"))
            n=data["fresh_requests"]
            if len(actual_replies)!=n or len(requests)!=n or int(row["fresh_model_requests"])!=n:
                raise ValueError("Provider, journal and trace counts disagree")
            replies+=n
            if row["condition"]=="A_to_B":
                if checksum(family/"native/A/result.json")!=row["source_A_sha256"]:
                    raise ValueError("Wrong replay source")
                if not all(read(directory/"pair.json").values()):
                    raise ValueError("Unmatched suffix admitted")
                if phase=="p2":
                    files=sorted((directory/"audit_boundary/dbs").glob("*.jsonl"))
                    digest={p.stem:checksum(p) for p in files}
                    if len(files)!=12 or sha256(json.dumps(digest,sort_keys=True,separators=(",",":")).encode()).hexdigest()!=row["boundary_state_sha256"]:
                        raise ValueError("Boundary database differs from the observed snapshot")
                verified_pairs+=1
        elif row["official_pass"] or row["status"] not in {"unpaired_prefix","blocked_by_A"}:
            raise ValueError("Missing outcome incorrectly classified")
    if counts!={"p1":4,"p2":16,"p3":6}:
        raise ValueError("Frozen cell count differs")
    print(json.dumps(dict(expected=counts,complete_trajectories=traces,paired_continuations=verified_pairs,
                          provider_replies=replies,public_recalculation=True)))

if __name__=="__main__":
    verify()
