import unittest

from parsing import extract_cpp, extract_json_object, extract_python, fill


class ParsingTests(unittest.TestCase):
    def test_nested_json_and_braces_inside_strings(self):
        text = 'notes {"output_mode": "tokens", "input_notes": "use {n}", "constraints": "n>=1", "numeric_tolerance": 0.0001, "extra": {"a": 1}}'
        data = extract_json_object(text)
        self.assertEqual(data["input_notes"], "use {n}")
        self.assertEqual(data["extra"]["a"], 1)

    def test_json_fence_wins_over_a_think_block(self):
        text = (
            '<think>{"output_mode": "exact"}</think>\n'
            '```json\n{"output_mode": "tokens", "numeric_tolerance": 1, "input_notes": "", "constraints": ""}\n```'
        )
        self.assertEqual(extract_json_object(text)["output_mode"], "tokens")

    def test_cpp_and_python_fences(self):
        cpp = extract_cpp("<think>skip</think>\n```cpp\nint main(){return 0;}\n```")
        self.assertIn("int main", cpp)
        self.assertNotIn("skip", cpp)
        python = extract_python("```python\ndef oracle(test_input: str) -> str:\n    return '1'\n```")
        self.assertIn("def oracle", python)

    def test_fill_leaves_problem_braces_alone(self):
        self.assertEqual(fill("Problem:\n<<PROBLEM>>", PROBLEM="vector<int> a{1}"), "Problem:\nvector<int> a{1}")


if __name__ == "__main__":
    unittest.main()
