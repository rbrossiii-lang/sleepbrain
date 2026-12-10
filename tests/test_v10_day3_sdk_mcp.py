import io
import json
import os
import tempfile
import unittest

from sleepbrain.mcp_server import SleepBrainMCPServer
from sleepbrain.sdk import SleepBrainEngine


class TestSleepBrainV10Day3SDKAndMCP(unittest.TestCase):
    def test_5_line_sdk_compile_retrieve_call_and_schemas(self):
        with tempfile.TemporaryDirectory() as tmp:
            sb = SleepBrainEngine(workspace_dir=tmp)
            code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['price'] = round(float(str(nr['price']).replace('$', '').replace(',', '')), 2)\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            sb.record_trace(
                "Parse USD price strings to float",
                code,
                [{"id": 1, "price": "$1,250.50"}],
                [{"id": 1, "price": 1250.5}],
                skill_name="parse_usd_price",
            )
            diff = sb.sleep(day=1)
            self.assertIn("parse_usd_price", diff.compiled)
            self.assertTrue(os.path.exists(sb.export_py_path))

            # Retrieve via BM25 and invoke on brand-new column name 'cost'!
            hits = sb.retrieve("Parse USD currency cost", input_schema_keys=["cost"])
            self.assertEqual(hits[0][0].name, "parse_usd_price")

            ok, val, msg = sb.call_skill("parse_usd_price", [{"id": 9, "cost": "$99.95"}], field="cost")
            self.assertTrue(ok, msg)
            self.assertEqual(val, [{"id": 9, "cost": 99.95}])

            # Export OpenAI, Anthropic, and MCP schemas cleanly
            self.assertEqual(len(sb.export_tool_schemas("openai")), 1)
            self.assertEqual(len(sb.export_tool_schemas("anthropic")), 1)
            self.assertEqual(sb.export_tool_schemas("mcp")[0]["name"], "skill:parse_usd_price")
            sb.close()

    def test_mcp_stdio_end_to_end_dynamic_tool_registration(self):
        """Day 3 Gate: record_trace -> dream_now -> tools/list exposes new tool -> tools/call succeeds."""
        with tempfile.TemporaryDirectory() as tmp:
            server = SleepBrainMCPServer(workspace_dir=tmp)
            code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['email'] = str(nr['email']).strip().lower()\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "sleepbrain_record_trace",
                        "arguments": {
                            "task_description": "Normalize customer email addresses",
                            "wake_code": code,
                            "sample_input": [{"id": 1, "email": " Alice@ACME.com "}],
                            "golden_output": [{"id": 1, "email": "alice@acme.com"}],
                            "skill_name": "normalize_email_mcp",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "sleepbrain_dream_now", "arguments": {"day": 1}},
                },
                {"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "skill:normalize_email_mcp",
                        "arguments": {
                            "rows": [{"id": 7, "contact_email": " BOB@LABS.AI "}],
                            "kwargs": {"field": "contact_email"},
                        },
                    },
                },
            ]

            stdin_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
            stdout_buf = io.StringIO()
            server.serve_stdio(stdin=stdin_buf, stdout=stdout_buf)

            responses = [json.loads(ln) for ln in stdout_buf.getvalue().strip().splitlines()]
            self.assertEqual(len(responses), 5)

            # Verify dynamic tool appeared in tools/list (#4)
            tool_names = [t["name"] for t in responses[3]["result"]["tools"]]
            self.assertIn("skill:normalize_email_mcp", tool_names)

            # Verify calling the dynamically compiled MCP tool succeeded on unseen column 'contact_email' (#5)
            call_payload = json.loads(responses[4]["result"]["content"][0]["text"])
            self.assertTrue(call_payload["ok"])
            self.assertEqual(call_payload["value"], [{"id": 7, "contact_email": "bob@labs.ai"}])


if __name__ == "__main__":
    unittest.main()
