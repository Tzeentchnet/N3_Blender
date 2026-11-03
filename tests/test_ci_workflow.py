from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"
CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
SETUP_PYTHON = "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"
SCRATCH = "${{ github.workspace }}/dist/ci-scratch"
EXPECTED_STEPS = [
    {
        "name": "Checkout (v7.0.1)",
        "uses": CHECKOUT,
        "with": {"persist-credentials": False},
    },
    {
        "name": "Set up Python (v7.1.0)",
        "uses": SETUP_PYTHON,
        "with": {"python-version": "3.13"},
    },
    {
        "name": "Compile Python",
        "run": "python -B -m compileall -q __init__.py n3_blender tools tests",
        "env": {"PYTHONPYCACHEPREFIX": "${{ github.workspace }}/dist/ci-pycache"},
    },
    {
        "name": "Prepare test scratch",
        "run": (
            'python -B -c "from pathlib import Path; '
            "Path('dist', 'ci-scratch').mkdir(parents=True, exist_ok=True)\""
        ),
    },
    {
        "name": "Run all unit tests",
        "run": "python -B -m unittest discover -s tests",
        "env": {
            "PYTHONDONTWRITEBYTECODE": "1",
            "TMP": SCRATCH,
            "TEMP": SCRATCH,
            "TMPDIR": SCRATCH,
        },
    },
    {"name": "Check manifest", "run": "python -B -m tools.check_manifest"},
    {
        "name": "Check repository consistency",
        "run": "python -B -m tools.check_consistency",
    },
    {
        "name": "Build disposable CI candidate",
        "run": "python -B -m tools.build_ci_archive",
    },
    {
        "name": "Validate candidate members and bytes",
        "run": (
            'python -B -c "from pathlib import Path; '
            "from tools.check_manifest import load_manifest; "
            "from tools.check_extension_archive import main; "
            "m = load_manifest(); raise SystemExit(main([str(Path('dist') / "
            "(m.identifier + '-' + m.version + '-ci-candidate.zip'))]))\""
        ),
    },
]


def unique_mapping(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate workflow key: {key}")
        result[key] = value
    return result


class PortableWorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # JSON is a YAML subset and permits structural checks without PyYAML.
        cls.workflow = json.loads(
            WORKFLOW.read_text(encoding="utf-8"), object_pairs_hook=unique_mapping
        )
        cls.job = cls.workflow["jobs"]["checks"]

    def assert_reviewed_steps(self, steps: list[dict[str, object]]) -> None:
        self.assertEqual(steps, EXPECTED_STEPS)

    def test_only_requested_unfiltered_events_are_enabled(self) -> None:
        self.assertEqual(
            self.workflow["on"],
            {"push": None, "pull_request": None, "workflow_dispatch": None},
        )
        self.assertEqual(set(self.workflow), {"name", "on", "permissions", "jobs"})
        self.assertEqual(set(self.workflow["jobs"]), {"checks"})

    def test_permissions_are_read_only(self) -> None:
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.job)

    def test_python_and_runner_matrix(self) -> None:
        self.assertEqual(self.job["runs-on"], "${{ matrix.os }}")
        self.assertEqual(
            self.job["strategy"],
            {
                "fail-fast": False,
                "matrix": {"os": ["ubuntu-24.04", "windows-2022"]},
            },
        )
        self.assertEqual(self.job["steps"][1]["with"], {"python-version": "3.13"})
        self.assertEqual(self.job["timeout-minutes"], 20)
        self.assertEqual(
            set(self.job), {"name", "runs-on", "timeout-minutes", "strategy", "steps"}
        )

    def test_actions_are_reviewed_immutable_refs_without_persisted_credentials(
        self,
    ) -> None:
        actions = [step for step in self.job["steps"] if "uses" in step]
        self.assertEqual([step["uses"] for step in actions], [CHECKOUT, SETUP_PYTHON])
        for action in actions:
            self.assertRegex(action["uses"], r"^actions/[a-z-]+@[0-9a-f]{40}$")
        self.assertEqual(actions[0]["with"], {"persist-credentials": False})
        self.assertIs(actions[0]["with"]["persist-credentials"], False)

    def test_required_commands_and_safe_step_shapes_are_exact(self) -> None:
        self.assert_reviewed_steps(self.job["steps"])
        self.assertNotRegex(
            json.dumps(self.workflow).lower(),
            r"\b(?:secrets|upload-artifact|download-artifact|create-release|publish)\b",
        )

    def test_unreviewed_publication_and_secret_steps_are_rejected(self) -> None:
        mutations = (
            {"name": "Upload", "uses": "actions/upload-artifact@v4"},
            {"name": "Publish", "run": "gh release create v1"},
            {
                "name": "Use secret",
                "run": "echo x",
                "env": {"TOKEN": "${{ secrets.TOKEN }}"},
            },
        )
        for mutation in mutations:
            with self.subTest(step=mutation):
                steps = copy.deepcopy(self.job["steps"])
                steps.append(mutation)
                with self.assertRaises(AssertionError):
                    self.assert_reviewed_steps(steps)

    def test_duplicate_mapping_keys_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate workflow key"):
            json.loads('{"on": {}, "on": {}}', object_pairs_hook=unique_mapping)


if __name__ == "__main__":
    unittest.main()
