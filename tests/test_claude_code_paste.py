import sys
import unittest
from pathlib import Path


PLUGIN = Path(__file__).resolve().parents[1] / "plugins/agent-mesh"


class DesktopPasteRegression(unittest.TestCase):
    def test_alphanumeric_paste_id_in_human_desktop_prompt(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core.providers.claude_code_history import _exact_draft

        draft = "只回复A1\n\n[mesh:00000000-0000-0000-0000-000000000001:0123456789abcdef00000000]"
        pasted = f'\n\n<pasted_content id="9af0">\n{draft}\n</pasted_content id="9af0">\n'
        for body, expected in (
            (pasted, True), (pasted.replace("9af0", "9af1", 1), False),
            (pasted + "extra", False), (pasted.replace("只回复A1", "只回复B1"), False),
        ):
            with self.subTest(body=body):
                row = {"type": "user", "clientPlatform": "desktop_app", "origin": {"kind": "human"},
                       "message": {"role": "user", "content": body}}
                self.assertEqual(_exact_draft(row, draft), expected)
