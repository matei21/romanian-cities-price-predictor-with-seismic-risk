"""Hand-label check of the regex extraction (scripts/text_features.py).

  python scripts/eval_text_features.py export [N]   -> data/raw/annotate_N.jsonl (random ads: id, city, title, description)
  python scripts/eval_text_features.py score        -> compares data/raw/labels.jsonl with the regex output
  python scripts/eval_text_features.py export-holdout 50 / score-holdout   -> same on fresh ads (labels_holdout.jsonl)

labels.jsonl: one JSON per ad with listing_id and the same keys as text_features.extract() without the
"txt_" prefix (n_bathrooms, has_balcony, has_parking, heating, compartimentare, year, floor, total_floors,
surface, new_build, seismic, address) plus neighborhood; null = not stated in the text.
"""
import json
import random
import sys

import pandas as pd

sys.path.insert(0, "scripts")
import build_dataset as bd  # noqa: E402
import text_features as tf  # noqa: E402

KEYS = ["n_bathrooms", "has_balcony", "has_parking", "heating", "compartimentare", "year", "floor", "total_floors",
        "surface", "new_build", "seismic"]


def load_ads():
    rows = [bd.parse_storia(x) for x in bd.read_jsonl("data/raw/raw_storia.jsonl")]
    rows += [bd.parse_olx(x) for x in bd.read_jsonl("data/raw/raw_olx.jsonl")]
    return {r["listing_id"]: r for r in rows}


def export(n, name="annotate", seed=1, exclude=()):
    ads = load_ads()
    skip = set()
    for path in exclude:
        skip |= {json.loads(l)["listing_id"] for l in open(path, encoding="utf-8") if l.strip()}
    ids = sorted(set(ads) - skip)
    random.Random(seed).shuffle(ids)
    # balance: half Storia, half OLX, all cities
    pick = [i for i in ids if i.startswith("storia")][: n // 2] + [i for i in ids if i.startswith("olx")][: n - n // 2]
    path = f"data/raw/{name}_{n}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for i in pick:
            a = ads[i]
            f.write(json.dumps({"listing_id": i, "city": a["city"], "title": a["title"], "description": a["description"]},
                               ensure_ascii=False) + "\n")
    print(f"{len(pick)} ads -> {path}")


def same(k, a, b):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if k == "surface":
        return abs(float(a) - float(b)) <= 1
    return str(a).lower() == str(b).lower()


def score(labels_path="data/raw/labels.jsonl", out_csv="data/text_extraction_eval.csv"):
    ads = load_ads()
    labels = [json.loads(l) for l in open(labels_path, encoding="utf-8") if l.strip()]
    res = []
    for lab in labels:
        a = ads[lab["listing_id"]]
        ex = tf.extract(a["title"], a["description"])
        for k in KEYS:
            gold, pred = lab.get(k), ex.get("txt_" + k)
            res.append({"key": k, "gold_set": gold is not None, "pred_set": pred is not None, "ok": same(k, gold, pred)})
    r = pd.DataFrame(res)
    out = r.groupby("key").agg(
        n=("ok", "size"), accuracy=("ok", "mean"), stated_in_text=("gold_set", "mean"),
        regex_found=("pred_set", "mean"),
    )
    tp = r[r.gold_set & r.pred_set].groupby("key")["ok"].mean().rename("precision_when_both")
    rec = r[r.gold_set].groupby("key")["pred_set"].mean().rename("recall")
    out = out.join(tp).join(rec).round(3)
    print(f"{len(labels)} labelled ads\n")
    print(out.to_string())
    out.to_csv(out_csv)


if __name__ == "__main__":
    if sys.argv[1] == "export":
        export(int(sys.argv[2]) if len(sys.argv) > 2 else 100)
    elif sys.argv[1] == "export-holdout":  # fresh ads, never used to tune the rules
        export(int(sys.argv[2]) if len(sys.argv) > 2 else 50, "holdout", seed=2, exclude=["data/raw/annotate_100.jsonl"])
    elif sys.argv[1] == "score-holdout":
        score("data/raw/labels_holdout.jsonl", "data/text_extraction_eval_holdout.csv")
    else:
        score()
