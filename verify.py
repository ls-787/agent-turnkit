"""Run local test suites in separate processes without installing the tools."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
projects = sorted(path.parent for path in ROOT.glob("*/pyproject.toml"))
failed = []
for project in projects:
    print(f"== {project.name} ==", flush=True)
    suite = f"test_{project.name}.py"
    run = subprocess.run([sys.executable, "-B", "-m", "unittest", suite], cwd=project)
    if run.returncode:
        failed.append(project.name)
print(f"{len(projects) - len(failed)}/{len(projects)} projects passed")
if failed:
    print("Failed:", ", ".join(failed), file=sys.stderr)
sys.exit(int(bool(failed) or not projects))
