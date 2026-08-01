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


def extract_fenced(text: str, languages: tuple[str, ...]) -> str | None:
    cleaned = strip_think(text)
    for language in languages:
        match = re.search(
            rf"```{language}\s*\n(.*?)```",
            cleaned,
            flags=re.DOTALL | re.IGNORECASE,
        )
        if match:
            return match.group(1).strip()
    match = re.search(r"```(?:[^\n`]*)\n(.*?)```", cleaned, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    return None


def extract_cpp(text: str) -> str:
    code = extract_fenced(text, ("cpp", "c++", "cc"))
    if code:
        return code
    cleaned = strip_think(text)
    if "int main" in cleaned:
        return cleaned.strip()
    return ""


def extract_python(text: str) -> str:
    code = extract_fenced(text, ("python", "py"))
    if code:
        return code
    cleaned = strip_think(text)
    if "def oracle" in cleaned:
        return cleaned.strip()
    return ""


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
