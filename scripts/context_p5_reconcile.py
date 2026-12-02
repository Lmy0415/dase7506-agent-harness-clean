"""Compare the four frozen decisions to the dispatch journals, replies and shared ledger."""
import json
from pathlib import Path

from scripts.context_p5_cart import MANIFEST, OUTPUT, RAW, digest
from src.upstream_budget import MODEL, cell_usage


def load(path: Path):
    return json.loads(path.read_text())


def main():
    order = [(241, "H"), (241, "H+P"), (479, "H+P"), (479, "H")]
    rows = load(OUTPUT / "live_cells.json")
    if [(r["idx"], r["arm"]) for r in rows] != order:
        raise ValueError("Unexpected P5 rows")
    bounds = load(MANIFEST)["boundaries"]
    ledger = {k: v for k, v in cell_usage().items() if k.startswith("p5/")}
    if len(ledger) != len(order):
        raise ValueError("Unexpected P5 ledger cells")
    output = []
    for row in rows:
        idx, arm = row["idx"], row["arm"]
        arm_path = arm.replace("+", "plus")
        folder = RAW / str(idx) / arm_path
        sent = load(folder / "provider_request.json")["messages"]
        reply = load(folder / "provider_reply.json")
        bill = ledger[f"p5/cart-v1/{idx}/{arm_path}"]
        reference = bounds[str(idx)]
        assert bill["attempts"] == bill["settled"] == 1 and bill["open"] == 0
        assert bill["models"] == [MODEL]
        assert bill["input_tokens"] == reply["usage"]["prompt_tokens"]
        assert bill["output_tokens"] == reply["usage"]["completion_tokens"]
        assert bill["cache_hit_tokens"] == reply["usage"]["prompt_cache_hit_tokens"]
        assert digest(sent) == row["treatment_input_sha256"] == reference["outbound_sha256"][arm]
        assert digest(reply["content"]) == row["response_sha256"]
        assert row == load(folder / "result.json")
        assert row["all_original_messages_reproduced"] and row["original_latest_receipt_equal"]
        assert row["matched_archive_dispatches"] and row["original_chat_turns_equal"] == row["decision"]
        for key in ("account_cart_sha256", "native_input_sha256", "boundary_state_sha256"):
            assert row[key] == reference[key]
        [log] = (folder / "world").rglob("api_calls.jsonl")
        executed = [json.loads(line) for line in log.read_text().splitlines()][row["boundary_dispatches"]:]
        operations = {
            "cart_reads": sum(r["method"].lower() == "get" and r["url"] == "/amazon/cart" for r in executed),
            "writes": sum(r["method"].lower() not in {"get", "head"} for r in executed),
            "total_dispatches": len(executed),
        }
        output.append({"case": idx, "arm": arm, **bill, "observed_operations": operations})
    (OUTPUT / "verified_requests.json").write_text(json.dumps(output, indent=2) + "\n")
    print(f"{len(output)} provider decisions matched to archived inputs, local replies, outcomes and ledger")


if __name__ == "__main__":
    main()
