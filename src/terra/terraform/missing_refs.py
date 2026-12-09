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

log = logging.getLogger('terra')

# Same character substitution the fixtf handlers use to build resource labels.
_LABEL_CHARS = "/.:|$,&#[]=!;"

# Attributes that equal the AWS id and can safely become a literal.
_LITERAL_ATTRS = ("id", "key_name")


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
