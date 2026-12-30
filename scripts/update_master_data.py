"""Update local Master data, then check the optional local Wheel subscription."""
import argparse
import os
from pathlib import Path

if __package__:
    from .solver_workspace import locations
else:
    from solver_workspace import locations
import subprocess
import sys


def update(root):
    print('Pulling this repository, including gakumasu-diff\\orig...', flush=True)
    result = subprocess.run(['git', 'pull', '--ff-only'], cwd=root)
    if result.returncode != 0:
        raise RuntimeError('Git pull failed; JSON conversion was not started.')
    print('Running gakumasu_diff_to_json.py...', flush=True)
    result = subprocess.run(
        [sys.executable, str(root / 'scripts' / 'gakumasu_diff_to_json.py')],
        cwd=root,
    )
    if result.returncode != 0:
        raise RuntimeError('Local JSON conversion failed; review the converter output above.')


def solver(root, *, publish, optional=False):
    core, wheel = locations(root)
    if not core:
        if optional and not os.environ.get("GKMS_CORE_ROOT") and not os.environ.get("GKMS_WHEEL_ROOT"):
            print("Public solver tools not installed. Skipping solver update.")
            return
        raise RuntimeError("Set GKMS_CORE_ROOT to a GKMSMainWheel checkout with solver/tools.")
    script = root / "scripts" / "solver_subscription.py"
    command = [sys.executable, "-B", "-X", "utf8", "-u", str(script), "--root", str(root)]
    if publish and wheel:
        command.append("--publish")
    elif publish and not optional:
        raise RuntimeError("Publishing needs the installed Wheel release compatibility tests.")
    print("Checking MasterTrans references, all manual modes, TOPS, HIF, tutorials, seminars, tours, "
          "competition sections, card pools, HIF selection and cost traces, drink slots, "
          "final stamina, score distribution, per-instance state and route A/B...", flush=True)
    report = (wheel or core) / "build" / "solver-update" / "index.html"
    if subprocess.run(command, cwd=root).returncode:
        raise RuntimeError(f"Solver check or publish failed. See the error above and the latest report at {report}")
    print(f"Solver audit report: {report}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--solver-check", action="store_true", help="Audit all manual modes, master references, effects and routes locally")
    options.add_argument("--solver-update", action="store_true", help="Audit all manual modes, master references, effects and routes, then publish eligible data")
    options.add_argument("--skip-solver", action="store_true", help="Only pull YAML and convert JSON")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    try:
        standalone = args.solver_check or args.solver_update
        if not standalone:
            update(root)
        if not args.skip_solver:
            solver(root, publish=not args.solver_check, optional=not standalone)
    except (OSError, RuntimeError) as error:
        print(f'Master data update failed: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
