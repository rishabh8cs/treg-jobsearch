"""Only these sections of profile.md ever leave the machine."""
import re

from src import log

SECTIONS = ("skills", "production experience", "project experience", "learning")
PRIVATE = re.compile(r"\S+@\S+|₹|\b\d+(\.\d+)?\s*(lpa|lakhs?)\b"
                     r"|\b(salary|ctc|phone|mobile|contact|resume)\b\s*(no\.?|number)?\s*[:=]", re.I)
NUMBER = re.compile(r"\+?\d[\d\s().-]{8,}\d")

class EmptyProfile(Exception):
    pass

def is_private(line):
    return bool(PRIVATE.search(line)) or any(
        len(re.sub(r"\D", "", found)) >= 10 for found in NUMBER.findall(line))

def parse(text):
    """Return (lines to send, fact count, lines withheld as private)."""
    kept, facts, held, keep = [], 0, 0, False
    for line in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
        line = line.strip()
        heading = re.match(r"(#+)\s*(.*)", line)
        if heading and len(heading.group(1)) <= 2:
            keep = heading.group(2).strip().lower() in SECTIONS
            if keep:
                kept.append(line)
        elif keep and line:
            if is_private(line):
                held += 1
            else:
                kept.append(line)
                facts += not heading
    return kept, facts, held

def withheld(text):
    return parse(text)[2]

def load_text(text):
    kept, facts, _ = parse(text)
    if not facts:
        raise EmptyProfile("profile.md has no skills or experience yet")
    return "\n".join(kept)

def load(path):
    text = path.read_text()
    if withheld(text):
        log.get("score").warning("%d profile line(s) looked private and were not sent", withheld(text))
    return load_text(text)
