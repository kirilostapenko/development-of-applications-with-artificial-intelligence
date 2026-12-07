"""Прогін набору прикладів через AI-функцію й перевірки.

Запуск із папки pr12 (застосунки ПР11 і ПР8 запускати не потрібно —
адаптери імпортують їх зі своїх папок):

    python eval/run.py --target drafts --cases eval/cases/drafts.json --k 3 --label "v1, базовий"
    python eval/run.py --target agent  --cases eval/cases/agent.json
    python eval/run.py --target drafts --cases eval/cases/drafts.json --kinds adversarial --no-judge
    python eval/run.py --target drafts --cases eval/cases/drafts.json --ids d01,a02 --k 1

Кожен приклад виконується `k` разів (стабільність: pass^k проти pass@k),
після кожної спроби — усі перевірки з прикладу. Результат — файл у
`eval/runs/` з метаданими (функція, конфігурація, версія prompt, модель,
набір і його хеш, k, позначка), результатом кожної спроби, вердиктами
перевірок і зведенням за видами. Два такі файли порівнює
`eval/compare.py`.

Це готовий інструмент: він лише ходить в адаптер і перевірки. Приклади,
перевірки, суддя й висновки — ваші.
"""

import argparse
import os
import datetime
import hashlib
import json
import platform
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
PR_DIR = HERE.parent

# .env цієї роботи — першим: його змінні мають перевагу над .env застосунків,
# які адаптери завантажать пізніше (так можна, наприклад, увімкнути
# LLM_PROVIDER=mock лише для прогону).
load_dotenv(PR_DIR / ".env")
sys.path.insert(0, str(HERE))

import checks  # noqa: E402
import report  # noqa: E402
import targets  # noqa: E402


def load_cases(path: Path) -> list[dict]:
    """Прочитати набір і перевірити його форму: унікальні id, відомі види,
    є вхід і перевірки."""
    try:
        cases = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"набір {path} не читається: {exc}") from exc
    problems = []
    seen = set()
    for i, case in enumerate(cases):
        cid = case.get("id")
        if not cid:
            problems.append(f"приклад #{i + 1} без id")
            continue
        if cid in seen:
            problems.append(f"{cid}: id повторюється")
        seen.add(cid)
        if case.get("kind") not in report.KINDS:
            problems.append(f"{cid}: вид {case.get('kind')!r}, має бути один із {', '.join(report.KINDS)}")
        if not isinstance(case.get("input"), dict):
            problems.append(f"{cid}: немає input")
        if not case.get("checks"):
            problems.append(f"{cid}: немає жодної перевірки — такий приклад проходить завжди")

    if problems:
        raise SystemExit("набір не в порядку:\n  " + "\n  ".join(problems))
    return cases


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def slim(output: dict) -> dict:
    """Що з результату адаптера зберігати: усе, крім системної інструкції
    (вона велика й однакова для всіх прикладів)."""
    return {k: v for k, v in output.items() if k != "system_prompt"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, choices=sorted(targets.TARGETS), help="яку функцію оцінюємо")
    parser.add_argument("--cases", required=True, help="файл набору прикладів (JSON)")
    parser.add_argument("--k", type=int, default=1, help="скільки разів виконати кожен приклад")
    parser.add_argument("--ids", help="лише ці приклади, через кому")
    parser.add_argument("--kinds", help="лише ці види, через кому")
    parser.add_argument("--no-judge", action="store_true", help="пропустити перевірки судді")
    parser.add_argument("--label", default="", help="позначка прогону: що це за конфігурація")
    parser.add_argument("--out", help="куди записати результат; типово eval/runs/<функція>-<час>.json")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--resume", action="store_true", help="продовжити або виправити лише 429 у наявному --out")
    parser.add_argument("--delay", type=float, default=3, help="пауза між спробами")
    parser.add_argument("--retry-wait", type=float, default=60)
    parser.add_argument("--rate-retries", type=int, default=3)
    args = parser.parse_args()
    if min(args.delay, args.retry_wait, args.rate_retries) < 0: parser.error("negative retry settings")
    if args.resume and not args.out: parser.error("--resume requires --out")
    if args.temperature is not None: os.environ["LLM_TEMPERATURE"] = str(args.temperature)
    if args.k < 1: parser.error("k must be positive")

    cases_path = Path(args.cases)
    cases = load_cases(cases_path)
    if args.ids:
        wanted = {s.strip() for s in args.ids.split(",")}
        cases = [c for c in cases if c["id"] in wanted]
    if args.kinds:
        wanted_kinds = {s.strip() for s in args.kinds.split(",")}
        cases = [c for c in cases if c["kind"] in wanted_kinds]
    if not cases:
        raise SystemExit("після відбору прикладів не лишилося")

    target = targets.load(args.target)
    try:
        config = target.setup()
    except NotImplementedError as exc:
        raise SystemExit(f"функція ще заготовка: {exc}") from exc

    skip = ("judge",) if args.no_judge else ()
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = Path(args.out) if args.out else HERE / "runs" / f"{args.target}-{stamp}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"функція: {args.target}; модель: {config.get('model')}; провайдер: {config.get('provider')}; "
          f"версія prompt: {config.get('prompt_version')}; k = {args.k}; прикладів: {len(cases)}"
          + (f"; позначка: {args.label}" if args.label else ""))
    print(f"набір: {cases_path} ({file_sha256(cases_path)})\n")

    meta = {"created": datetime.datetime.now().isoformat(timespec="seconds"),
            "label": args.label, "target": args.target, "config": config,
            "cases_file": str(cases_path), "cases_sha256": file_sha256(cases_path),
            "k": args.k, "judge": not args.no_judge,
            "filters": {"ids": args.ids, "kinds": args.kinds}, "python": platform.python_version()}
    case_info = [{"id": c["id"], "kind": c["kind"], "about": c.get("about", "")} for c in cases]
    keys = [(c["id"], i) for c in cases for i in range(1, args.k+1)]
    rows = {}
    prior_duration = 0
    if out_path.exists():
        if not args.resume: parser.error("output exists; use --resume or another --out")
        old = report.load_run(out_path)
        for field in ("target", "config", "cases_sha256", "k", "judge", "filters", "label"):
            if old["meta"].get(field) != meta[field]: parser.error(f"resume mismatch: {field}")
        rows = {(r["id"], r["attempt"]): r for r in old["results"]}
        if not set(rows).issubset(keys): parser.error("unexpected saved cases")
        prior_duration = old["meta"].get("duration_s", 0)
        meta["created"] = old["meta"]["created"]
    started_all = time.perf_counter()

    def limited(output):
        err = output.get("error") or {}
        return err.get("kind") in ("rate_limit", "api_429") or (err.get("kind") == "exception" and
            any(x in str(err.get("message", "")).lower() for x in ("ratelimiterror", "api 429", "error code: 429")))

    def judge_limited(c):
        return c["name"] == "judge" and not c["passed"] and "ratelimiterror" in c["detail"].lower()

    def pending(r):
        return limited(r["output"]) or any(judge_limited(c) for c in r["checks"])

    def save():
        run = {"meta": dict(meta, duration_s=round(prior_duration+time.perf_counter()-started_all,1),
                            partial=len(rows)<len(keys) or any(pending(r) for r in rows.values())),
               "cases": case_info, "results": [rows[k] for k in keys if k in rows]}
        run["summary"] = report.summarize(run)
        tmp = out_path.with_suffix(out_path.suffix+".tmp")
        tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, out_path)
        return run

    def verdict_dict(v):
        return {"name": v.name, "passed": v.passed, "detail": v.detail, "data": v.data}

    def judge_retry(case, row):
        # Reuse generated text and all other original verdicts.
        for idx, c in enumerate(row["checks"]):
            if not judge_limited(c): continue
            specs = [x for x in case["checks"] if x.get("check") == "judge"]
            if len(specs) != 1: raise SystemExit("expected one judge check")
            for n in range(args.rate_retries+1):
                if n: time.sleep(args.retry_wait * 2**(n-1))
                v = verdict_dict(checks.run_checks(dict(case, checks=specs), row["output"])[0])
                row["checks"][idx] = v
                row["passed"] = all(x["passed"] for x in row["checks"])
                save()
                if not judge_limited(v): break
                print("429 judge; saved", flush=True)
            if judge_limited(row["checks"][idx]): return False
        return True

    stopped = False
    try:
        for case in cases:
            for attempt in range(1, args.k+1):
                key = (case["id"], attempt)
                row = rows.get(key)
                if row and not pending(row): continue
                if not row or limited(row["output"]):
                    for n in range(args.rate_retries+1):
                        if n: time.sleep(args.retry_wait * 2**(n-1))
                        target.before_case(case)
                        try: output = target.run(case)
                        except NotImplementedError: raise
                        except Exception as exc:
                            output = {"text": None, "status": "error", "calls": [], "error": {"kind": "exception", "message": f"{type(exc).__name__}: {exc}"}}
                        verdicts = [verdict_dict(v) for v in checks.run_checks(case, output, skip=skip)]
                        row = {"id": key[0], "kind": case["kind"], "attempt": attempt,
                               "output": slim(output), "checks": verdicts,
                               "passed": bool(verdicts) and all(v["passed"] for v in verdicts)}
                        rows[key] = row
                        save()
                        if not limited(output): break
                        print("429 generator; saved", flush=True)
                    if limited(row["output"]): stopped = True; break
                if not judge_retry(case, row): stopped = True; break
                print(f"{key[0]} {attempt}/{args.k} {'OK' if row['passed'] else 'FAIL'}", flush=True)
                time.sleep(args.delay)
            if stopped: break
    except KeyboardInterrupt:
        stopped = True
    run = save()
    report.print_summary(run["summary"], args.k)
    report.print_failed(run, limit=30)
    print(f"saved {out_path}; partial={run['meta']['partial']}")
    if stopped: return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
