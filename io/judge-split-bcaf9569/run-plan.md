# Split judge: run commands, ready after the merge

Store row id: `bcaf9569-0648-4556-9aca-f45e98f64909`. None of these has been run. Fire them only after Krishna's verdict of Merge and Cheech's merge.

Run them in the main checkout at the merged tip, because the 153-pair inputs live in its `io/`. Every run records the split identity in its folder. Any later run under another identity is refused.

```bash
cd /mnt/DATA01/include/www.deepily.ai/projects/lupin
export LUPIN_ROOT="$PWD" PYTHONPATH="$PWD/src"
PY=.venv/bin/python
```

## 1. Official sanity runs, one each

Any miss stops the work and goes to Rick. The old 24 have no stance, so every pair goes to the answer judge. The asked set gives its 16 bare-yes pairs to the tagger.

```bash
S=io/judge-split-bcaf9569/sanity
mkdir -p $S
$PY -m cosa.research.judge_validation.flips --split --pairs src/cosa/research/judge_validation/minimal_pairs.json --folder $S
$PY -m cosa.research.judge_validation.flips --split --pairs src/cosa/research/judge_validation/asked_pairs.json --folder $S
git show 874434d27:io/judge-split-bcaf9569/reference/tagger_pairs.json > $S/tagger_pairs.json
sha256sum $S/tagger_pairs.json | cut -c1-16    # expect f6fe12265769e162
$PY -m cosa.research.judge_validation.tag_checks pairs --pairs $S/tagger_pairs.json --folder $S
```

Each prints its count and the ids it missed. Exit 0 means all passed, 1 a miss, and 2 a refusal.

## 2. Three runs on the 153 seen yes pairs

Go on only if section 1 is all clear. The inputs are copied byte for byte from `diagnostic-asked/`, and nothing there is written.

```bash
for r in 1 2 3; do
  F=io/judge-validation/split-r$r
  mkdir -p $F
  cp -p io/judge-validation/diagnostic-asked/sample.jsonl io/judge-validation/diagnostic-asked/labels-final.jsonl $F/
  sha256sum $F/sample.jsonl $F/labels-final.jsonl | cut -c1-16    # expect 4737247666467223 and 4a259abe1feff80a
done
for r in 1 2 3; do
  $PY -m cosa.research.judge_validation.scoring run --split --folder io/judge-validation/split-r$r --cards io/judge-validation/pool-v4/cards.jsonl > /tmp/split-r$r.log 2>&1 &
done
wait
```

## 3. Counts only

```bash
git show c343e18c6:io/judge-split-bcaf9569/reference/tag1-reference.jsonl > io/judge-split-bcaf9569/tag1-reference.jsonl
sha256sum io/judge-split-bcaf9569/tag1-reference.jsonl | cut -c1-16    # expect 250b4cc04e6f0a73
$PY -m cosa.research.judge_validation.tag_checks report \
  --verdicts io/judge-validation/split-r1/verdicts.jsonl --verdicts io/judge-validation/split-r2/verdicts.jsonl --verdicts io/judge-validation/split-r3/verdicts.jsonl \
  --labels io/judge-validation/split-r1/labels-final.jsonl --reference io/judge-split-bcaf9569/tag1-reference.jsonl \
  --exclude 027b4aa788119e80 --exclude 0f9840a0aa094d1e --exclude 302be7ddc45a29ef --exclude 42cdbb4772d7ef89
```

The report gives, per run:

- routes, and the counts of each `adds` value;
- right forecasts passed and wrong ones caught, as `[ count, of ]`;
- unreadable replies;
- tag 1 on all 25 reference items (`tag1_all`) and again without the four excluded ones (`tag1_without`), each with its confusion;
- tag 2 (`tag2`).

`differ` counts the pairs whose call, `adds` or `changes_work` is not the same in all three runs.

Tag 2 is read against the settled labels in `labels-final.jsonl`, where Rick's answer decides. It counts only the items that both the reference and the run tag `condition`.

The tag checker does not split Rick's agreement by section A (28), section B (6) and the 21 walkthrough lines. Take those from the counting script the noise run used. It is not in the tree.
