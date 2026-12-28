"""Update local Master data, then check the optional local Wheel subscription."""
import argparse
import os
from pathlib import Path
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
    wheel = Path(os.environ.get("GKMS_WHEEL_ROOT", r"D:\chinosk6\gkms-local-wheel"))
    script = wheel / "tools" / "solver_update.py"
    if optional and not script.is_file() and "GKMS_WHEEL_ROOT" not in os.environ:
        print("Local Wheel tools not installed. Skipping solver update.")
        return
    command = [sys.executable, "-B", "-X", "utf8", "-u", str(script), "--root", str(root)]
    if publish:
        command.append("--publish")
    if subprocess.run(command, cwd=root).returncode:
        raise RuntimeError("Solver update failed. Check the Wheel report and Git status above.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--solver-check", action="store_true", help="Only run offline A/B, without publishing")
    options.add_argument("--solver-update", action="store_true", help="Only run A/B and publish eligible data")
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
