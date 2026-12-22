#!/usr/bin/env python3

"""Citeproc-py 0.6.0 missing locale term compatibility patch."""

import re
import sys
from pathlib import Path

path = Path(sys.argv[1]) / "citeproc" / "model.py"
source = path.read_text(encoding="utf-8")

pattern = r"(?m)^([ \t]+)text = term\.single[ \t]*$"

def replacement(match):
    indent = match.group(1)
    return (
        indent + "if term is None:\n"
        + indent + "    return None\n"
        + indent + "text = term.single"
    )

source, count = re.subn(pattern, replacement, source)

if count == 0:
    raise RuntimeError(
        "Expected citeproc-py patch location not found."
    )

compile(source, str(path), "exec")
path.write_text(source, encoding="utf-8")

print(f"Citeproc compatibility patch applied: {count} locations")
