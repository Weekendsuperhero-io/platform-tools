#!/usr/bin/env python3
"""Exercise snapshot adoption, real Pkl/YAML generation, lint and drift checks."""

from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]


def main():
    with tempfile.TemporaryDirectory(prefix="shared-workflows-") as temporary:
        repo = Path(temporary)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / ".cache").mkdir()
        cache = ROOT / ".cache/workflow-tools"
        cache.mkdir(parents=True, exist_ok=True)
        (repo / ".cache/workflow-tools").symlink_to(cache, target_is_directory=True)
        subprocess.run([sys.executable, str(ROOT / "scripts/sync-workflows.py"), "--repo", str(repo)], check=True)
        github = repo / ".github"
        (github / "index.pkl").write_text('import "vendor/platform-tools/pkl/opentofu.pkl"\nimport "vendor/platform-tools/pkl/actionlint.pkl"\noutput {\n  files {\n    ["workflows/opentofu.yml"] = opentofu.output\n    ["actionlint.yml"] = actionlint.output\n  }\n}\n')
        script = github / "vendor/platform-tools/render_workflows.py"
        command = [sys.executable, str(script), "--repo", str(repo)]
        subprocess.run(command, check=True)
        subprocess.run([*command, "--check", "--lint"], check=True)
        subprocess.run([*command, "--check"], check=True)  # Proven unchanged inputs reuse the check.
        target = github / "workflows/opentofu.yml"
        generated = target.read_bytes()
        target.write_bytes(generated + b"# deliberate output drift\n")
        failure = subprocess.run([*command, "--check"], capture_output=True, text=True)
        if failure.returncode == 0 or "Workflow YAML drifted" not in failure.stderr:
            raise AssertionError(f"Output drift was not detected: {failure.stdout} {failure.stderr}")
        target.write_bytes(generated)
        stale = github / "workflows/stale.yml"
        stale.write_bytes(generated)
        failure = subprocess.run([*command, "--check"], capture_output=True, text=True)
        if failure.returncode == 0 or "stale generated file" not in failure.stderr:
            raise AssertionError("Stale generated YAML was not detected")
        subprocess.run(command, check=True)
        if stale.exists():
            raise AssertionError("Render did not remove stale generated YAML")
        subprocess.run([*command, "--check"], check=True)
        runner_policy = github / "vendor/platform-tools/pkl/runners.pkl"
        original = runner_policy.read_bytes()
        runner_policy.write_bytes(original + b"\n// accidental edit\n")
        failure = subprocess.run([*command, "--check"], capture_output=True, text=True)
        if failure.returncode == 0 or "snapshot changed" not in failure.stderr:
            raise AssertionError("An edited dependency snapshot was not rejected")
        runner_policy.write_bytes(original)
        if "warp-custom-linux-2404-x64-4x" not in generated.decode():
            raise AssertionError("The default runner is no longer the BYOC Linux label")
        # A consumer that asks for a runner group and adds a step of its own.
        (github / "pkl").mkdir()
        (github / "pkl/opentofu.pkl").write_text(
            'amends "../vendor/platform-tools/pkl/opentofu.pkl"\n'
            'import "../vendor/platform-tools/pkl/runners.pkl"\n'
            'runsOn = runners.group("ExampleRunners")\n'
            'setup {\n  new { name = "Example setup"; run = "true" }\n}\n')
        index = github / "index.pkl"
        index.write_text(index.read_text().replace(
            '"vendor/platform-tools/pkl/opentofu.pkl"', '"pkl/opentofu.pkl"'))
        subprocess.run(command, check=True)
        subprocess.run([*command, "--check", "--lint"], check=True)
        grouped = target.read_text()
        if "    runs-on:\n      group: ExampleRunners\n" not in grouped or "warp-custom" in grouped:
            raise AssertionError(f"A runner group was not written as `group: <name>`:\n{grouped}")
        names = [line.split("name: ", 1)[1] for line in grouped.splitlines() if line.startswith("      - name: ")]
        if names[:3] != ["Checkout", "Example setup", "Restore workflow tools"]:
            raise AssertionError(f"The consumer's setup step is not right after the checkout: {names[:3]}")
        if "permissions:\n  contents: read\njobs:" not in grouped:
            raise AssertionError(f"By default the token does more than read the repository:\n{grouped}")
        # A consumer that adds a permission and a variable of its own.
        consumer = github / "pkl/opentofu.pkl"
        plain = consumer.read_text()
        consumer.write_text(
            plain + 'permissions { `id-token` = "write" }\n'
            'env { ["EXAMPLE_URL"] = "https://cache.example.com" }\n')
        subprocess.run(command, check=True)
        subprocess.run([*command, "--check", "--lint"], check=True)
        added = target.read_text()
        if "permissions:\n  contents: read\n  id-token: write\njobs:" not in added:
            raise AssertionError(f"The consumer's permission was not added to reading the repository:\n{added}")
        if "      TF_INPUT: \"false\"\n" not in added or "      EXAMPLE_URL: https://cache.example.com\n    steps:" not in added:
            raise AssertionError(f"The consumer's variable is not after the job's own:\n{added}")
        # A variable the job sets itself is refused, and the refused render writes nothing.
        consumer.write_text(plain + 'env { ["TF_INPUT"] = "true" }\n')
        failure = subprocess.run(command, capture_output=True, text=True)
        if failure.returncode == 0 or "jobEnv.containsKey" not in failure.stdout + failure.stderr:
            raise AssertionError(f"A variable the job sets itself was not refused: {failure.stdout} {failure.stderr}")
        if target.read_text() != added:
            raise AssertionError("A refused render changed the workflow")
        consumer.write_text(plain)
        subprocess.run(command, check=True)
        if target.read_text() != grouped:
            raise AssertionError("Taking the permission and the variable away did not give the workflow back")
        # A group with no name is refused, and the refused render writes nothing.
        consumer.write_text(consumer.read_text().replace('"ExampleRunners"', '""'))
        failure = subprocess.run(command, capture_output=True, text=True)
        if failure.returncode == 0 or "!isEmpty" not in failure.stdout + failure.stderr:
            raise AssertionError(f"A runner group with no name was not refused: {failure.stdout} {failure.stderr}")
        if target.read_text() != grouped:
            raise AssertionError("A refused render changed the workflow")
        print("Shared workflow generation, lint, cached checks and drift detection passed")


if __name__ == "__main__":
    main()
