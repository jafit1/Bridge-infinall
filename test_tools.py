import json
import unittest

from tool_protocol import parse_tool_calls, prepare_messages

TOOLS = [{
    "type": "function",
    "function": {
        "name": "write",
        "description": "Write a file",
        "parameters": {
            "type": "object",
            "properties": {"filePath": {"type": "string"}, "content": {"type": "string"}},
            "required": ["filePath", "content"],
        },
    },
}]


class ToolProtocolTests(unittest.TestCase):
    def test_parse_xml_call(self):
        text = 'Creating it.\n<tool_call>{"name":"write","arguments":{"filePath":"a.txt","content":"hi"}}</tool_call>'
        visible, calls = parse_tool_calls(text, {"write"})
        self.assertEqual(visible, "Creating it.")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].name, "write")
        self.assertEqual(json.loads(calls[0].arguments)["filePath"], "a.txt")

    def test_parse_plain_json_fallback(self):
        text = '{"name":"write","arguments":{"filePath":"b.txt","content":"x"}}'
        visible, calls = parse_tool_calls(text, {"write"})
        self.assertEqual(visible, "")
        self.assertEqual(len(calls), 1)

    def test_unknown_tool_is_not_a_call(self):
        text = '<tool_call>{"name":"delete","arguments":{}}</tool_call>'
        visible, calls = parse_tool_calls(text, {"write"})
        self.assertEqual(len(calls), 0)
        self.assertIn("delete", visible)

    def test_prepare_flattens_tool_results(self):
        messages = [
            {"role": "system", "content": "Be concise."},
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "write", "arguments": "{}"},
            }]},
            {"role": "tool", "tool_call_id": "call_1", "name": "write", "content": "done"},
        ]
        history, prompt = prepare_messages(messages, TOOLS)
        self.assertIn("[System instructions]", history[0]["content"])
        self.assertIn("[Assistant requested tools", history[1]["content"])
        self.assertIn("[Tool result: write]", prompt)
        self.assertIn("AVAILABLE TOOLS", prompt)


if __name__ == "__main__":
    unittest.main()
