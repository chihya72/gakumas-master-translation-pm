"""Build subscription candidates without changing any Wheel checkout."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import io
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile
from urllib.error import URLError
from urllib.request import Request, urlopen

from solver_workspace import locations

HERE = Path(__file__).resolve().parent
CORE, PLUGIN = locations(HERE.parent)
if CORE is None:
    raise RuntimeError("Set GKMS_CORE_ROOT to a GKMSMainWheel checkout with solver/tools.")
WHEEL = PLUGIN or CORE
TOOLS = CORE / "solver" / "tools"
sys.path.insert(0, str(TOOLS))
import solver_bench as bench
import solver_audit as audit
import solver_scenes
from solver_update import choose, compare, contents, selection_history, local_inputs as core_inputs

integration = None
if PLUGIN:
    sys.path.append(str(PLUGIN / "tools"))
    import solver_integration as integration
    os.environ.setdefault("GKMS_JSON_INCLUDE", str(PLUGIN / "upstream/gkms-localify-dmm/src/deps"))

ASSET = "solver/solver-v1.json"
UPSTREAM = "https://github.com/yuzeis/GKMSMainWheel.git"
FORK = "https://github.com/chihya72/GKMSMainWheel.git"
FEED = "https://github.com/chihya72/gkms_texture_data.git"


class CoreUpgrade(ValueError):
    """A JSON-only subscription cannot change the native data layout."""


def git(repo, *args, env=None):
    return subprocess.check_output(["git", "-C", repo, *args], env=env).decode().strip()


def remote(repo, url, branch):
    return git(repo, "ls-remote", "--exit-code", url, "refs/heads/" + branch).split()[0]


def wheel_release_tag(tags):
    """Select a published Wheel build and the public solver commit it points to."""
    versions = {}
    for line in tags:
        oid, ref = line.split()
        match = re.fullmatch(r"refs/tags/(v(\d+)\.(\d+)\.(\d+)-wheel(?:-([0-9a-f]{6}))?)(\^\{\})?", ref)
        if not match:
            continue
        tag, major, minor, patch, suffix, peeled = match.groups()
        key = (int(major), int(minor), int(patch), bool(suffix))
        builds = versions.setdefault(key, {})
        if peeled or tag not in builds:
            builds[tag] = oid  # prefer the peeled commit of annotated tags
    if not versions:
        raise ValueError("No published Wheel version tag found")
    builds = versions[max(versions)]
    if len(builds) == 1:
        return next(iter(builds.items()))
    # Commit prefixes have no chronological ordering. Use the release marked
    # latest on GitHub, never the lexicographically greatest commit prefix.
    url = "https://api.github.com/repos/chihya72/GKMSMainWheel/releases/latest"
    tag = json.loads(public_bytes(url, 1024 * 1024))["tag_name"]
    if tag not in builds:
        raise ValueError(f"Latest Wheel release {tag} does not match the published version tags")
    return tag, builds[tag]


def sources():
    tags = git(CORE, "ls-remote", "--tags", FORK, "refs/tags/v*-wheel*").splitlines()
    tag, commit = wheel_release_tag(tags)
    return dict(tag=tag, tag_commit=commit, fork_main=remote(CORE, FORK, "main"),
                upstream=remote(CORE, UPSTREAM, "main"))


def merge_core(work, commits):
    """Mirror wheel.ps1 Export-ReleaseCore without modifying the submodule checkout."""
    objects = work / "objects"
    objects.mkdir()
    existing = git(CORE, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    env = dict(os.environ, GIT_OBJECT_DIRECTORY=str(objects), GIT_ALTERNATE_OBJECT_DIRECTORIES=existing)
    for url, oid in ((FORK, commits["fork_main"]), (UPSTREAM, commits["upstream"])):
        obj = subprocess.check_output(["git", "-C", CORE, "cat-file", "--batch-check"],
                                      text=True, input=oid + "\n", env=env)
        if obj.strip().endswith(" missing"):
            git(CORE, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                "--no-auto-maintenance", url, oid, env=env)
    tree = git(CORE, "merge-tree", "--write-tree", commits["fork_main"], commits["upstream"],
               env=env).splitlines()[0]
    print(f"Wheel {commits['tag']}, merged main tree {tree[:10]}", flush=True)
    return tree, env


def release_source(commits):
    """Find a completed paired build, never a prepare-only or debug export."""
    latest = None
    for manifest in sorted((WHEEL / "build").glob("*/release/sources.json"), reverse=True):
        run = manifest.parents[1]
        mobile = run / "wheel" / "dmm" / "src" / "ExamMobile"
        metadata = manifest.parent / "wheel" / "android" / "output-metadata.json"
        if not (mobile / "MobileEngine.cpp").is_file() or not metadata.is_file():
            continue
        try:
            basis = json.loads(manifest.read_bytes())
            version = json.loads(metadata.read_bytes())["elements"][0]["versionName"]
            match = version == commits["tag"] and basis["fork"] == commits["tag_commit"]
            info = dict(release=run.name, release_tag=version, release_fork=basis["fork"],
                        release_upstream=basis["upstream"], release_wheel=basis["wheel"],
                        release_state="matched_tag" if match else "different_tag")
        except (KeyError, IndexError, TypeError, ValueError, OSError):
            continue
        if match:
            return info, mobile
        if latest is None:
            latest = info
    return latest or dict(release=None, release_state="unavailable"), None


def build(folder, commit, mirror, revision, env):
    src = folder / "build" / "exam-solver" / "GKMSMainWheel"
    parts = ["GakumasCLI", "LICENSE", "NOTICE"]
    if folder.name == "fork":
        parts.append("solver/engine")
    archive = subprocess.check_output(["git", "-C", CORE, "-c", "core.autocrlf=false",
                                       "archive", "--format=zip", commit, *parts], env=env)
    with zipfile.ZipFile(io.BytesIO(archive)) as files:
        files.extractall(src)
    native = src / "GakumasCLI" / "native"
    # The existing mobile generator writes these two numbers as constants.
    # Never relabel tables from a new native format as a compatible update.
    if not re.search(r"gk_exam_rules_version\(void\)\s*\{\s*return 91;", (native / "api.cpp").read_text("utf8")) or not re.search(
            r"#define\s+GKMS_LAYOUT_VERSION\s+27\b", (native / "gkms_state.h").read_text("utf8")):
        raise CoreUpgrade("Native rules/layout changed. Review the plugin before publishing data.")
    subprocess.run(["pwsh.exe", "-NoProfile", "-File", TOOLS / "prepare_exam_solver.ps1",
                    "-CoreSource", src, "-MasterSource", mirror / "orig", "-Python", sys.executable],
                   cwd=folder, check=True)
    version = (mirror / "master-version.txt").read_text("utf-8-sig").strip()
    subprocess.run([sys.executable, "-B", "-X", "utf8", TOOLS / "build_solver_pack.py",
                    "--from-master", "--core", src, "--master", version, "--revision", str(revision),
                    "--out", folder], cwd=folder, check=True, stdout=subprocess.PIPE)
    return folder / "solver-v1.json"


def replay_release(work, mobile, files, winner, rows, report):
    engines = report["engines"]
    if mobile is None:
        engines["release_probe"] = "unavailable"
        return
    # Older adapters predate TOPS and goal selection. Compare only the
    # positions they can represent, using their own loader and patched headers.
    ordinary = [row for row in rows if not row.get("goalMode") and
                row["mode"] in ("Lesson", "Audition", "Tower")]
    try:
        folder = work / "release"
        folder.mkdir()
        probe = bench.compile_probe(folder, exported=mobile)
        live = bench.replay(probe, files["live"], ordinary)
        candidate = bench.replay(probe, files[winner], ordinary)
        delta = report["release_ab"] = compare(candidate, live)
        if not ordinary or delta["losses"] or delta["incomparable"] == len(ordinary) or any(
                "error" in row for row in candidate):
            raise ValueError("Existing Wheel build could not replay the candidate without regressions")
        # Older clients share their card table across modes. Alpha is a Refine-only card.
        # Record synthetic off-mode controls separately from attainable TOPS cases.
        alpha = {key: bench.check_alpha(probe, files[key]) for key in ("live", winner)}
        report["release_alpha"] = alpha
        if any(not item["ok"] for item in alpha[winner] if item["expectedLost"]):
            raise ValueError("Existing Wheel build failed the Refine alpha draw/reshuffle test.")
        scope = report["alpha_scope"]
        if any(not item["ok"] for item in alpha[winner]) and (
                not scope["refineOnly"] or scope["otherSources"] or scope["lostTiers"] != [0, 1]):
            raise ValueError("Review non-Refine alpha sources on the legacy loader before publishing.")
        engines["release_probe"] = "replayed"
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        engines.update(release_probe="failed", release_error=str(exc))


def evaluate(work, files, report, orig, mobile):
    packs = {key: contents(path.read_bytes()) for key, path in files.items()}
    names = {key: set(bench.card_names(pack[3])) for key, pack in packs.items()}
    added = set.union(*names.values()) - names["live"]
    source = audit.Master(orig)
    report["manualScenes"] = source.scenes
    plans = {row["id"]: solver_scenes.PLANS.get(row["planType"]) for row in source.tables["cards"]}
    rows = list(bench.cases(added, plans))
    report["replayModes"] = dict(Counter(row["mode"] for row in rows))
    print(f"Offline replay: {len(rows)} synthetic positions, {len(added)} new card levels", flush=True)
    report["data"] = ("unchanged" if all(pack == packs["live"] for pack in packs.values())
                      else "candidate_changes")
    report["selections"] = selection_history(orig, source.sources)
    core = work / "fork" / "build" / "exam-solver" / "GKMSMainWheel"
    merged = bench.compile_probe(work / "fork", core=core, integration=integration)
    report["scope"] = "core+plugin" if integration else "core"
    candidates = [key for key in files if key != "live"]
    report["alpha"] = {name: bench.check_alpha(merged, files[name]) for name in candidates}
    if any(not item["ok"] for rows_for_pack in report["alpha"].values() for item in rows_for_pack):
        raise ValueError("Incorrect alpha removal or reshuffle in the current engine.")
    audits = report["audits"] = {}
    titles = {**bench.SECTIONS, **(integration.SECTIONS if integration else {})}
    for name in candidates:
        # Both candidate tables must run on the plugin engine. Identical raw
        # tables share coverage, even if only the subscription revision differs.
        if name == "upstream" and packs[name] == packs["fork"]:
            audits[name] = audits["fork"]
        else:
            audits[name] = source.analyze(bench.effects(
                merged, files[name], orig, sources=source.sources,
                phase_selections=report["selections"]["phaseSelections"], integration=integration))
        item = audits[name]
        item["core"] = audit.classify(item)
        print(f"{name}: {item['rows']} master records, {item['assertions']} checks, "
              f"{item['unsupported']} unsupported, {item['linked']} linked issues", flush=True)
        for failure in item["failures"]:
            if section := failure.get("section"):
                details = failure.get("error") or f"expected {failure.get('expected')}, got {failure.get('actual')}"
                print(f"{name} / {titles.get(section, section)} / {failure['case']}: {details}", flush=True)
    checks = {item["core"] for item in audits.values()}
    if "ok" not in checks:
        report["core"] = "needs_core" if "needs_core" in checks else "review"
    results = {key: bench.replay(merged, path, rows) for key, path in files.items()}
    report.update(samples=len(rows), added=len(added), merged=results,
                  vs_live={k: compare(results[k], results["live"]) for k in candidates})
    if "upstream" in files:
        report["pack_ab"] = compare(results["fork"], results["upstream"])
        try:
            # Raw upstream does not have the plugin-specific selection ABI.
            # Run both unmodified desktop libraries in separate Python processes.
            def desktop(name):
                src = work / name / "build" / "exam-solver" / "GKMSMainWheel"
                stream = "".join(json.dumps(row) + "\n" for row in rows)
                out = subprocess.check_output([sys.executable, "-B", "-X", "utf8",
                       TOOLS / "desktop_compare.py", src], input=stream, encoding="utf8", timeout=300)
                results = [json.loads(line) for line in out.splitlines()]
                if len(results) != len(rows):
                    raise ValueError(f"Missing desktop results for {name}")
                return results
            fork, other = desktop("fork"), desktop("upstream")
            report.update(desktop_core=fork, upstream_core=other, core_ab=compare(fork, other))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            report.setdefault("candidate_errors", {})["upstream_core"] = str(exc)
    for key in ("core_ab", "pack_ab", "vs_live"):
        if key in report:
            print(key, report[key])
    if "ok" not in checks:
        raise ValueError("No candidate passed the effect audit. See the per-record diagnostics.")
    winner = choose(packs, results, audits)
    report["core"] = audits[winner]["core"]
    report["data"] = "unchanged" if packs[winner] == packs["live"] else "changed"
    report["selected"] = winner
    report["alpha_scope"] = audit.alpha_scope(source.tables, audits[winner]["chains"])
    replay_release(work, mobile, files, winner, rows, report)
    return None if packs[winner] == packs["live"] else winner


def master_state(root):
    if git(root, "status", "--porcelain", "--", "gakumasu-diff/orig", "gakumasu-diff/master-version.txt"):
        raise ValueError("Uncommitted source YAML or master version. Keep local edits out of the feed.")
    return git(root, "rev-parse", "HEAD:gakumasu-diff/orig", "HEAD:gakumasu-diff/master-version.txt")


def local_inputs():
    stamps = core_inputs()
    stamps["orchestrator"] = Path(__file__).stat().st_mtime_ns
    if PLUGIN:
        for base, pattern in (("tools", "solver_*"), ("solver", "*"), ("tools", "export-core.ps1")):
            for path in (PLUGIN / base).glob(pattern):
                if path.is_file():
                    stamps["integration/" + path.name] = path.stat().st_mtime_ns
    return stamps


def inputs_for(root, feed, commits, release, mobile):
    return dict(master=master_state(root), sources=commits, tools=local_inputs(),
                workspace=git(WHEEL, "rev-parse", "HEAD"), release=release,
                exported={str(p.relative_to(mobile)): p.stat().st_mtime_ns
                          for p in mobile.rglob("*") if p.is_file()} if mobile else {},
                head=git(feed, "rev-parse", "HEAD"), feed=git(feed, "rev-parse", "HEAD:" + ASSET))


def public_bytes(url, limit):
    """Use the Windows HTTP client on connection and response read timeouts."""
    try:
        request = Request(url, headers={"Accept": "application/json", "User-Agent": "GakumasLocalify-Solver-Check"})
        with urlopen(request, timeout=15) as response:
            return response.read(limit + 1)
    except (URLError, TimeoutError) as exc:
        if os.name != "nt" or not isinstance(getattr(exc, "reason", exc), TimeoutError):
            raise
    # Both URLs are constructed locally. Preserve normal certificate checks
    # and verify the same tag, asset URL and bytes regardless of transport.
    command = """
$ErrorActionPreference = 'Stop'
$headers = @{Accept='application/json'; 'User-Agent'='GakumasLocalify-Solver-Check'}
$result = Invoke-WebRequest -Uri $env:GKMS_CHECK_URL -Headers $headers -ConnectionTimeoutSeconds 18 -OperationTimeoutSeconds 30
$bytes = $result.RawContentStream.ToArray()
[Console]::OpenStandardOutput().Write($bytes,0,[Math]::Min($bytes.Length,[int]$env:GKMS_CHECK_LIMIT))
"""
    return subprocess.check_output(["pwsh.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                   env=dict(os.environ, GKMS_CHECK_URL=url, GKMS_CHECK_LIMIT=str(limit + 1)),
                                   timeout=40)


def check_reference(feed, before, report, *, required):
    """Never use cached network observations as evidence of publication."""
    old = json.loads(before)["revision"]
    ref = report["reference"] = dict(local_revision=old, state="unverified")
    try:
        head = ref["local_head"] = git(feed, "rev-parse", "HEAD")
        ref["remote_head"] = remote(feed, FEED, "master")
        if (git(feed, "branch", "--show-current") != "master" or head != ref["remote_head"]
                or head != report["inputs"]["head"]):
            ref["state"] = "mismatch"
            raise ValueError("Local feed differs from remote master. Check for an unpushed commit or stale checkout.")
        if (git(feed, "status", "--porcelain", "--", ASSET) or (feed / ASSET).read_bytes() != before
                or subprocess.check_output(["git", "-C", feed, "show", f"{head}:{ASSET}"]) != before):
            ref["state"] = "mismatch"
            raise ValueError("Local solver data differs from the audited Git revision")
        manifest = json.loads(public_bytes("https://texture.gakumas.cn/api/gkms_solver_data", 1024 * 1024))
        ref["public_tag"] = manifest["tag_name"]
        url = f"https://cf.gakumas.cn/gkms_solver_data/v{old}/solver-v1.json"
        if ref["public_tag"] != f"v{old}" or manifest["assets"][0]["browser_download_url"] != url:
            ref["state"] = "mismatch"
            raise ValueError("The public solver revision or asset URL differs from Git")
        if public_bytes(url, len(before)) != before:
            ref["state"] = "mismatch"
            raise ValueError("The public solver data differs from Git")
        ref["state"] = "matched"
    except (OSError, HTTPException, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError) as exc:
        ref["error"] = str(exc)
        if required:
            raise ValueError(f"Cannot confirm the public solver baseline: {exc}") from exc
        print(f"Local comparison only. {exc}", flush=True)


def confirm_inputs(root, feed, before, report, publish):
    check_reference(feed, before, report, required=publish)
    if publish:
        commits = sources()
        if (inputs_for(root, feed, commits, *release_source(commits)) != report["inputs"]
                or git(root, "rev-parse", "HEAD") != remote(root, "origin", "main")):
            raise ValueError("Master data, feed or solver sources moved. Run make update again.")


def publish(root, feed, before, candidate, report):
    confirm_inputs(root, feed, before, report, True)
    if report["engines"]["release_probe"] != "replayed":
        raise ValueError("Review the existing Wheel build compatibility before publishing a new data revision.")
    head = report["reference"]["local_head"]
    old = json.loads(before)["revision"]
    if json.loads(candidate)["revision"] != old + 1:
        raise ValueError("Unexpected solver revision")
    asset = feed / ASSET
    # Network checks can take a while. Never overwrite edits made during them.
    if (git(feed, "branch", "--show-current") != "master" or git(feed, "rev-parse", "HEAD") != head
            or git(feed, "status", "--porcelain", "--", ASSET) or asset.read_bytes() != before):
        raise ValueError("Local feed changed during verification. No files overwritten.")
    asset.write_bytes(candidate)
    git(feed, "commit", "--only", "-m", f"Update solver data to v{old+1}", "--", ASSET)
    commit = git(feed, "rev-parse", "HEAD")
    if (git(feed, "rev-parse", commit+"^") != head or git(feed, "diff", "--name-only", head, commit) != ASSET
            or subprocess.check_output(["git", "-C", feed, "show", f"{commit}:{ASSET}"]) != candidate):
        raise ValueError("Unexpected local commit. Not pushing.")
    report["local_commit"] = commit
    try:
        git(feed, "push", FEED, commit + ":refs/heads/master")
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Push failed. Check local feed commit {commit} against remote master before retrying.") from exc
    print(f"Pushed solver v{old+1}. The existing R2 workflow handles distribution.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    feed = root.parent / "gkms_texture_data"
    live = feed / ASSET
    dest = WHEEL / "build" / "solver-update"
    dest.mkdir(parents=True, exist_ok=True)
    report_path = dest / "report.json"
    report = dict(status="failed", data="unknown", core="unknown")
    print(f"Report: {dest / 'index.html'}", flush=True)
    try:
        if git(feed, "status", "--porcelain", "--", ASSET):
            raise ValueError("Local solver-v1.json is modified. The published reference must be clean.")
        before = live.read_bytes()
        revision = json.loads(before)["revision"]
        commits = sources()
        release, mobile = release_source(commits)
        inputs = inputs_for(root, feed, commits, release, mobile)
        report.update(inputs=inputs, current=revision,
                      reference=dict(local_revision=revision, local_head=inputs["head"], state="unverified"),
                      engines=dict(**commits, **release, workspace=inputs["workspace"], release_probe="pending"))
        if args.publish and report_path.exists():
            try:
                last = json.loads(report_path.read_bytes())
            except json.JSONDecodeError:
                last = {}
            if (isinstance(last, dict) and last.get("status") == "unchanged" and last.get("inputs") == inputs
                    and last.get("core") == "ok" and last.get("audits") and not last.get("candidate_errors")
                    and last.get("engines", {}).get("release_probe") != "failed"):
                report = dict(last, status="failed")
                confirm_inputs(root, feed, before, report, True)
                report["status"] = "unchanged"
                print("Reusing full audit for identical inputs.")
                return
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            work = Path(tmp)
            tree, env = merge_core(work, commits)
            report["engines"]["merged_tree"] = tree
            # Read a stable baseline throughout the audit, even if Git moves.
            baseline = work / "baseline.json"
            baseline.write_bytes(before)
            files = {"live": baseline}
            candidates = {"fork": tree, "upstream": commits["upstream"]}
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = {name: pool.submit(build, work / name, commit, root / "gakumasu-diff", revision+1, env)
                        for name, commit in candidates.items()}
                for key, job in jobs.items():
                    try:
                        files[key] = job.result()
                    except (ValueError, OSError, subprocess.SubprocessError) as exc:
                        report.setdefault("candidate_errors", {})[key] = str(exc)
                        if key == "fork":
                            raise  # a standalone upstream cannot replace the release engine
            selected = evaluate(work, files, report, root / "gakumasu-diff" / "orig", mobile)
            if not selected:
                confirm_inputs(root, feed, before, report, args.publish)
                synced = report["reference"]["state"] == "matched"
                report["status"] = "unchanged" if synced else "local_only"
                print(f"Candidate matches {'public' if synced else 'local'} solver v{revision}. No commit or push.")
                return
            payload = files[selected].read_bytes()
            saved = dest / f"candidate-v{revision+1}.json"
            saved.write_bytes(payload)
            print(f"Selected {selected}: {saved}")
            if args.publish:
                publish(root, feed, before, payload, report)
            else:
                check_reference(feed, before, report, required=False)
            report["status"] = "pushed" if args.publish else "preview"
    except Exception as exc:
        if isinstance(exc, CoreUpgrade):
            report["core"] = "needs_core"
        report["error"] = str(exc)
        raise
    finally:
        audit.write_report(dest, report)
        for line in audit.summary(report):
            print(line, flush=True)


if __name__ == "__main__":
    main()
