"""uitiorg CI inventory: where every job can run, and which runner rules it breaks.

    python3 ci_inventory.py fetch                 # read-only GitHub API calls into out/raw/
    python3 ci_inventory.py check [--strict]      # rule report from out/raw/ (exit 1 with --strict on violations)
    python3 ci_inventory.py placement [--runs N]  # runners that actually ran each workflow's last N runs

Needs the gh CLI (logged in with org read access) and PyYAML. Output stays in out/, which git ignores:
it names private repositories, so never commit it to this public repository.
"""
import argparse, base64, json, re, subprocess, sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ORG = "uitiorg"
OUT = Path(__file__).parent / "out"
RAW = OUT / "raw"

CAPABILITY = {"trusted", "heavy", "check"}
MACHINE = {"juucheol", "oracle-a1", "chuncheon", "semugpt-dev", "semugpt-prod", "juuc"}
LEGACY = {"macos", "arm64", "x64", "linux", "zerro-ci-light", "primary"}
NO_SECRET_RUNNER_LABEL = "juuc"  # runners carrying this label must never receive secrets
SECRETS_ALLOWED_ANYWHERE = re.compile(r"^(GITHUB_TOKEN|SLACK_[A-Z_]*WEBHOOK[A-Z_]*)$")
HOSTED = re.compile(r"^(ubuntu|windows|macos)-", re.I)
RUNS_ON_LINE = re.compile(r"^\s+runs-on:")
PIN = re.compile(r"#\s*pin:\s*\S")


def gh(path, paginate=False):
    cmd = ["gh", "api", path] if not paginate else ["gh", "api", "--paginate", "--slurp", path]
    p = subprocess.run(cmd, capture_output=True, text=True)
    return json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else None


def file_at(repo, path, ref):
    d = gh(f"repos/{ORG}/{repo}/contents/{path}?ref={ref}")
    return base64.b64decode(d["content"]).decode("utf-8", "replace") if isinstance(d, dict) and "content" in d else None


def fetch_repo(meta):
    repo, default = meta["name"], (meta.get("defaultBranchRef") or {}).get("name") or "main"
    pages = gh(f"repos/{ORG}/{repo}/branches?per_page=100", paginate=True) or []
    names = {b["name"] for page in pages for b in page}
    refs = [default] + [b for b in ("develop", "main", "master") if b in names and b != default]
    workflows = []
    for w in (gh(f"repos/{ORG}/{repo}/actions/workflows?per_page=100") or {}).get("workflows", []):
        if not w["path"].startswith(".github/workflows/"):
            continue  # dynamic workflows (dependabot, pages) have no file
        files = {ref: t for ref in refs if (t := file_at(repo, w["path"], ref)) is not None}
        workflows.append({"id": w["id"], "path": w["path"], "state": w["state"], "files": files})
    (RAW / f"{repo}.json").write_text(json.dumps({"repo": repo, "refs": refs, "workflows": workflows}, ensure_ascii=False))
    return repo, len(workflows)


def cmd_fetch(_):
    RAW.mkdir(parents=True, exist_ok=True)
    repos = json.loads(subprocess.run(["gh", "repo", "list", ORG, "--limit", "500", "--json", "name,isArchived,defaultBranchRef"],
                                      capture_output=True, text=True, check=True).stdout)
    runners = (gh(f"orgs/{ORG}/actions/runners?per_page=100") or {}).get("runners", [])
    (RAW / "_runners.json").write_text(json.dumps([{"name": r["name"], "status": r["status"], "labels": [l["name"] for l in r["labels"]]} for r in runners]))
    with ThreadPoolExecutor(8) as ex:
        for repo, n in ex.map(fetch_repo, [r for r in repos if not r["isArchived"]]):
            print(f"{repo}: {n} workflows", file=sys.stderr)


def labels_of(runs_on):
    """Static label list, or None when runs-on is an expression."""
    if isinstance(runs_on, str):
        return None if "${{" in runs_on else [runs_on]
    if isinstance(runs_on, list):
        return None if any("${{" in str(x) for x in runs_on) else [str(x) for x in runs_on]
    if isinstance(runs_on, dict):
        labs = runs_on.get("labels") or []
        return [labs] if isinstance(labs, str) else [str(x) for x in labs]
    return None


def jobs():
    """One row per (repo, workflow, ref, job) with a runs-on; reusable-workflow callers have none."""
    for f in sorted(p for p in RAW.glob("*.json") if not p.name.startswith("_")):
        d = json.loads(f.read_text())
        for w in d["workflows"]:
            for ref, text in w["files"].items():
                try:
                    doc = yaml.safe_load(text) or {}
                except yaml.YAMLError:
                    continue
                lines = text.splitlines()
                pin_flags = [bool(PIN.search(lines[i]) or (i and PIN.search(lines[i - 1])))
                             for i, l in enumerate(lines) if RUNS_ON_LINE.match(l)]
                with_runs_on = [(k, j) for k, j in (doc.get("jobs") or {}).items() if isinstance(j, dict) and "runs-on" in j]
                aligned = len(pin_flags) == len(with_runs_on)
                env_text = yaml.dump(doc.get("env") or {})
                for i, (key, job) in enumerate(with_runs_on):
                    body = yaml.dump(job) + env_text
                    yield {"repo": d["repo"], "path": w["path"], "state": w["state"], "ref": ref, "job": key,
                           "labels": labels_of(job["runs-on"]),
                           "pinned": pin_flags[i] if aligned else None,
                           "secrets": sorted(set(re.findall(r"secrets\.([A-Za-z0-9_]+)", body)))}


def matching(labels, runners):
    want = {l.lower() for l in labels}
    return [r for r in runners if want <= {l.lower() for l in r["labels"]}]


def cmd_check(args):
    runners = json.loads((RAW / "_runners.json").read_text())
    rows = [r for r in jobs() if r["state"] == "active"]
    seen, found = set(), defaultdict(list)
    for r in rows:
        ident = (r["repo"], r["path"], r["job"], tuple(r["labels"] or ()))
        if ident in seen:
            continue  # same job on several refs
        seen.add(ident)
        where = f"{r['repo']} `{r['path'].rsplit('/', 1)[-1]}` → {r['job']}"
        labs = r["labels"]
        if labs is None:
            found["동적 runs-on (수동 확인)"].append((where, "expression"))
            continue
        low = {l.lower() for l in labs}
        if any(HOSTED.match(l) for l in low):
            found["GitHub-hosted 사용 (금지)"].append((where, ", ".join(labs)))
            continue
        hits = matching(labs, runners)
        if not hits:
            found["맞는 러너 없음"].append((where, ", ".join(labs)))
        risky = [s for s in r["secrets"] if not SECRETS_ALLOWED_ANYWHERE.match(s)]
        if risky and any(NO_SECRET_RUNNER_LABEL in {l.lower() for l in h["labels"]} for h in hits):
            found[f"secret 잡이 `{NO_SECRET_RUNNER_LABEL}` 러너로 갈 수 있음"].append((where, ", ".join(risky)))
        if low & MACHINE and r["pinned"] is False:
            found["기계 지정에 `# pin:` 이유 없음"].append((where, ", ".join(sorted(low & MACHINE))))
        if low & LEGACY:
            found["옛 라벨 사용 (옮길 대상)"].append((where, ", ".join(sorted(low & LEGACY))))
        if not low - {"self-hosted"}:
            found["`self-hosted`만 지정 (아무 러너로나 감)"].append((where, ""))
    violations = ("GitHub-hosted 사용 (금지)", "맞는 러너 없음", f"secret 잡이 `{NO_SECRET_RUNNER_LABEL}` 러너로 갈 수 있음", "기계 지정에 `# pin:` 이유 없음")
    print(f"# CI 러너 규칙 점검\n\n잡 {len(seen)}개(활성 워크플로, 기본·develop·main 브랜치). 러너 {len(runners)}대.\n")
    print("| 항목 | 개수 | 위반 |\n|---|---:|---|")
    for k in sorted(found, key=lambda k: (k not in violations, k)):
        print(f"| {k} | {len(found[k])} | {'예' if k in violations else ''} |")
    for k in sorted(found, key=lambda k: (k not in violations, k)):
        print(f"\n## {k}\n")
        for where, detail in sorted(found[k]):
            print(f"- {where}" + (f" — {detail}" if detail else ""))
    if args.strict and any(found[k] for k in violations):
        sys.exit(1)


def cmd_placement(args):
    tasks = []
    for f in sorted(p for p in RAW.glob("*.json") if not p.name.startswith("_")):
        d = json.loads(f.read_text())
        tasks += [(d["repo"], w) for w in d["workflows"] if w["state"] == "active"]

    def runs(t):
        repo, w = t
        out = []
        for run in (gh(f"repos/{ORG}/{repo}/actions/workflows/{w['id']}/runs?status=completed&per_page={args.runs}") or {}).get("workflow_runs", []):
            for j in (gh(f"repos/{ORG}/{repo}/actions/runs/{run['id']}/jobs?per_page=100") or {}).get("jobs", []):
                if j.get("runner_name"):
                    out.append((repo, w["path"], j["name"], j["runner_name"], run["created_at"][:10]))
        return out

    with ThreadPoolExecutor(8) as ex:
        hits = [x for out in ex.map(runs, tasks) for x in out]
    hosted = lambda name: name.startswith("GitHub Actions")
    count = Counter("GitHub-hosted" if hosted(x[3]) else x[3] for x in hits)
    print(f"# 실제 실행 위치\n\n활성 워크플로 {len(tasks)}개, 최근 완료 실행 {args.runs}회씩, 잡 {len(hits)}건.\n")
    print("| 러너 | 잡 |\n|---|---:|")
    for name, n in count.most_common():
        print(f"| {name} | {n} |")
    if any(hosted(x[3]) for x in hits):
        print("\n## GitHub-hosted에서 돈 잡\n")
        for repo, path, job, _, at in sorted((x for x in hits if hosted(x[3])), key=lambda x: x[4], reverse=True):
            print(f"- {at} {repo} `{path.rsplit('/', 1)[-1]}` → {job}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    c = sub.add_parser("check")
    c.add_argument("--strict", action="store_true")
    p = sub.add_parser("placement")
    p.add_argument("--runs", type=int, default=4)
    args = ap.parse_args()
    {"fetch": cmd_fetch, "check": cmd_check, "placement": cmd_placement}[args.cmd](args)


if __name__ == "__main__":
    main()
