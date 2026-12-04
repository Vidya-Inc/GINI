"""Validate and split GINI's ChatML JSONL dataset into train/val files.

Optionally blends in a subset of general open-source instruction data from
Hugging Face (`--mix-hf`) when run in Colab/Kaggle so QLoRA fine-tuning keeps
strong general reasoning and coding ability without overfitting.
"""
import argparse
import json
import random
from pathlib import Path
from typing import Dict, List

DEFAULT_SYSTEM = (
    "You are GINI, VIDYA's local AI assistant. Be clear, honest, and concise. "
    "Mirror the user's language (English or Hinglish). Never invent facts or "
    "claim capabilities you do not have."
)
VALID_ROLES = {"system", "user", "assistant"}


def load_jsonl(path: Path) -> List[Dict]:
    records: List[Dict] = []
    with path.open("r", encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line:
                continue
            obj = json.loads(line)
            msgs = obj.get("messages")
            if not isinstance(msgs, list) or len(msgs) < 2:
                raise ValueError(f"{path}:{line_no}: 'messages' must have at least 2 turns")
            for turn in msgs:
                role = turn.get("role")
                content = turn.get("content")
                if role not in VALID_ROLES or not isinstance(content, str) or not content.strip():
                    raise ValueError(f"{path}:{line_no}: invalid message turn {turn!r}")
            if not any(m["role"] == "assistant" for m in msgs):
                raise ValueError(f"{path}:{line_no}: missing assistant turn")
            records.append({"messages": msgs})
    return records


def load_hf_mix(dataset_name: str, limit: int, seed: int) -> List[Dict]:
    """Optional general instruction mix (requires `datasets` in Colab/Kaggle)."""
    from datasets import load_dataset  # type: ignore

    ds = load_dataset(dataset_name, split="train")
    ds = ds.shuffle(seed=seed).select(range(min(limit, len(ds))))
    mixed: List[Dict] = []
    for row in ds:
        if "messages" in row and isinstance(row["messages"], list):
            msgs = [
                {"role": m["role"], "content": str(m["content"]).strip()}
                for m in row["messages"]
                if m.get("role") in VALID_ROLES and str(m.get("content", "")).strip()
            ]
            if msgs and msgs[0]["role"] != "system":
                msgs.insert(0, {"role": "system", "content": DEFAULT_SYSTEM})
            if len(msgs) >= 3:
                mixed.append({"messages": msgs})
        elif "instruction" in row and "output" in row:
            user_text = str(row["instruction"]).strip()
            extra = str(row.get("input", "")).strip()
            if extra:
                user_text = f"{user_text}\n\n{extra}"
            assistant_text = str(row["output"]).strip()
            if user_text and assistant_text:
                mixed.append({
                    "messages": [
                        {"role": "system", "content": DEFAULT_SYSTEM},
                        {"role": "user", "content": user_text},
                        {"role": "assistant", "content": assistant_text},
                    ]
                })
    return mixed


def write_jsonl(path: Path, rows: List[Dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare GINI training & validation JSONL.")
    parser.add_argument("--seed-file", type=Path,
                        default=Path(__file__).parent / "dataset" / "gini_seed.jsonl")
    parser.add_argument("--out-dir", type=Path,
                        default=Path(__file__).parent / "dataset" / "prepared")
    parser.add_argument("--val-ratio", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--mix-hf", type=str, default="",
                        help="Optional HF dataset (e.g. yahma/alpaca-cleaned) to blend in")
    parser.add_argument("--mix-count", type=int, default=300)
    args = parser.parse_args()

    records = load_jsonl(args.seed_file)
    seed_count = len(records)

    if args.mix_hf:
        extra = load_hf_mix(args.mix_hf, args.mix_count, args.seed)
        records.extend(extra)
        print(f"Mixed {len(extra)} general samples from {args.mix_hf}")

    rng = random.Random(args.seed)
    rng.shuffle(records)

    val_size = max(1, int(len(records) * args.val_ratio)) if len(records) >= 4 else 0
    val_rows = records[:val_size]
    train_rows = records[val_size:]

    write_jsonl(args.out_dir / "train.jsonl", train_rows)
    write_jsonl(args.out_dir / "val.jsonl", val_rows)
    print(
        f"Prepared {len(train_rows)} train + {len(val_rows)} val examples "
        f"(seed={seed_count}) -> {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
