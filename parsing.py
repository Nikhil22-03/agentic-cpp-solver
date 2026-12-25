import ast
import json
import re


def fill(template: str, **parts: str) -> str:
    text = template
    for key, value in parts.items():
        text = text.replace(f"<<{key}>>", str(value))
    return text


def strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


def message_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
        return "".join(parts)
    return str(content)


FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\n]*)$")


def _fences(lines: list[str]):
    start = None
    marker = ""
    for index, line in enumerate(lines):
        match = FENCE.fullmatch(line)
        if not match:
            continue
        fence, tail = match.groups()
        if start is None:
            start, marker = index, fence
        elif fence[0] == marker[0] and len(fence) >= len(marker) and not tail.strip():
            yield start, index
            start = None
    if start is not None:
        yield start, None


def fenced_blocks(text: str):
    lines = strip_think(text).splitlines()
    for start, end in _fences(lines):
        if end is not None:
            yield "\n".join(lines[start + 1 : end])


def has_main(code: str) -> bool:
    code = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])\'', " ", code, flags=re.DOTALL)
    return bool(re.search(
        r"\b(?:(?:int|signed(?:\s+int)?|(?:std\s*::\s*)?int32_t)\s+main\s*\([^)]*\)(?:\s*noexcept)?"
        r"|auto\s+main\s*\([^)]*\)\s*->\s*int\b)\s*\{",
        code,
    ))


def _has_oracle(code: str) -> bool:
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return any(isinstance(node, ast.FunctionDef) and node.name == "oracle" for node in tree.body)


def _extract_code(text: str, has_entry) -> str:
    cleaned = strip_think(text)
    if any(_fences(cleaned.splitlines())):
        return next((block.strip() for block in reversed(list(fenced_blocks(cleaned))) if has_entry(block)), "")
    return cleaned if has_entry(cleaned) else ""


def extract_cpp(text: str) -> str:
    return _extract_code(text, has_main)


def extract_python(text: str) -> str:
    return _extract_code(text, _has_oracle)


def extract_samples(problem: str) -> list[dict[str, str]]:
    lines = problem.splitlines()
    fences = dict(_fences(lines))
    headings = []
    example = None
    pending_input = None
    index = 0
    while index < len(lines):
        if index in fences:
            end = fences[index]
            if end is None:
                break
            index = end + 1
            continue
        line = lines[index].strip()
        title = re.sub(r"^#{1,6}\s+|\s+#+$", "", line)
        title = re.sub(r"^(\*\*|__)(.*?)\1", r"\2", title).rstrip(":").strip()
        sample = re.fullmatch(r"Sample\s+(Input|Output)(?:\s+(\d+))?", title, re.IGNORECASE)
        group = re.fullmatch(r"Examples?(?:\s+(\d+))?", title, re.IGNORECASE)
        io = re.fullmatch(r"(Input|Output)(?:\s+(\d+))?(?::\s*(.+))?", title, re.IGNORECASE)
        if sample:
            side, number = sample.groups()
            headings.append((index, ("sample", number or "1"), side.lower(), None))
        elif group:
            example = (index, group[1])
            pending_input = None
            headings.append((index, None, None, None))
        elif io and example is not None:
            side, number, inline = io.groups()
            side = side.lower()
            number = number or example[1]
            if number:
                key = (example[0], number)
            elif side == "input":
                pending_input = index
                key = (example[0], index)
            else:
                key = (example[0], pending_input) if pending_input is not None else None
                pending_input = None
            headings.append((index, key, side, inline))
        elif re.match(r"#{1,6}\s+\w", line) or re.match(
            r"^(?:explanation|notes?|constraints|input|output)\s*(?::|$)", title, re.IGNORECASE,
        ):
            example = None
            headings.append((index, None, None, None))
        index += 1

    pairs = {}
    gaps = {}
    ambiguous = set()
    for (index, key, side, inline), (stop, *_) in zip(headings, headings[1:] + [(len(lines),)]):
        if key is None:
            continue
        start = index + 1
        while start < stop and not lines[start].strip():
            start += 1
        if side == "input":
            gaps[key] = start - index
        if inline is not None:
            if side == "input" and re.match(r"\w+\s*=", inline):
                continue
            body = [inline]
        elif start in fences:
            end = fences[start]
            body = lines[start + 1 : end] if end is not None and end < stop else []
        else:
            body = lines[start:stop]
            if side == "output" and start - index > max(2, gaps.get(key, 0)):
                body = []  # More blank lines than after its input: the output is empty, this is prose.
            elif side == "output":
                body = body[:next((i for i, line in enumerate(body) if not line.strip()), len(body))]
            else:
                while body and not body[-1].strip():
                    body.pop()
        if not body and not (side == "input" and start in fences and fences[start] is not None):
            continue
        pair = pairs.setdefault(key, {})
        if side in pair:
            ambiguous.add(key)
        pair[side] = "\n".join(body)
    return [
        {"input": pair["input"], "output": pair["output"]}
        for key, pair in pairs.items()
        if key not in ambiguous and "input" in pair and pair.get("output", "").strip()
    ]


def _balanced_object(text: str, start: int) -> str | None:
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def extract_json_object(text: str) -> dict | None:
    cleaned = strip_think(text)
    candidates = []
    for match in re.finditer(r"```(?:json)?\s*\n(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE):
        candidates.append(match.group(1).strip())
    start = 0
    while True:
        brace = cleaned.find("{", start)
        if brace == -1:
            break
        obj = _balanced_object(cleaned, brace)
        if obj:
            candidates.append(obj)
            start = brace + len(obj)
        else:
            start = brace + 1
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None
