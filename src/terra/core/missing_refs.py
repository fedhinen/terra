"""Replace references to dependencies that do not exist in AWS with their literal id.

A resource can point at something that was deleted (an EC2 instance whose key pair is
gone, for example). terra writes `aws_key_pair.name.id` and then tries to import the
key pair, which fails. Without a fix the reference stays unresolved and the dependency
loop never converges. Here the reference becomes the plain string, which is what the
resource really holds in AWS.
"""
import glob
import logging
import os
import re

from terra.core import context

log = logging.getLogger('terra')

# Kept inside the workspace so `--resume` and merge runs know what is gone from AWS.
MISSING_FILE = "missing-deps.txt"

# Same character substitution the fixtf handlers use to build resource labels.
_LABEL_CHARS = "/.:|$,&#[]=!;"

# Attributes that equal the AWS id and can safely become a literal.
_LITERAL_ATTRS = ("id", "key_name")


def remember(pkey: str) -> None:
    """Record a "type.id" dependency that does not exist in AWS (in memory and in the workspace)."""
    if pkey in context.missing_deps:
        return
    context.missing_deps.append(pkey)
    try:
        with open(MISSING_FILE, "a") as f:
            f.write(pkey + "\n")
    except OSError as exc:
        log.debug("Could not write %s: %s", MISSING_FILE, exc)


def load() -> None:
    """Load the dependencies recorded by an earlier run in this workspace."""
    try:
        with open(MISSING_FILE) as f:
            for line in f:
                line = line.strip()
                if line and line not in context.missing_deps:
                    context.missing_deps.append(line)
    except OSError:
        pass


def is_missing(rtype: str, name: str) -> bool:
    return f"{rtype}.{name}" in context.missing_deps


def tf_label(name: str) -> str:
    return "".join("_" if c in _LABEL_CHARS else c for c in name)


def _pattern(rtype: str, name: str) -> re.Pattern:
    return re.compile(rf'(?:data\.)?{re.escape(rtype)}\.{re.escape(tf_label(name))}\.(?:{"|".join(_LITERAL_ATTRS)})\b')


def unlink_missing(missing, dirs=(".", "imported")) -> int:
    """Rewrite references to each "type.id" in `missing`. Returns the number of files changed."""
    patterns = []
    for entry in missing:
        rtype, _, name = entry.partition(".")
        if rtype and name:
            patterns.append((entry, _pattern(rtype, name), '"' + name.replace('"', '\\"') + '"'))
    if not patterns:
        return 0

    changed = 0
    for d in dirs:
        for path in glob.glob(os.path.join(d, "aws_*.tf")):
            try:
                with open(path) as f:
                    text = f.read()
                new = text
                for _, rx, literal in patterns:
                    new = rx.sub(lambda _m, lit=literal: lit, new)
                if new != text:
                    with open(path, "w") as f:
                        f.write(new)
                    changed += 1
            except OSError as exc:
                log.warning("Could not rewrite references in %s: %s", path, exc)
    if changed:
        log.info("Replaced references to %d missing resource(s) with their literal id in %d file(s): %s",
                 len(patterns), changed, ", ".join(e for e, *_ in patterns))
    return changed
