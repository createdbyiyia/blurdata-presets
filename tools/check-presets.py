#!/usr/bin/env python3
"""Structure checks for catalog.json and every preset it lists.

usage: python3 tools/check-presets.py [--base REF] [--allow-off ID:key,key ...]

Errors (exit status 1), besides the structure checks below:
  - a preset turns off (builtin false) a detector that its published version (REF, default origin/main) did
    not turn off, or a new preset turns one off. The apps apply preset updates on launch, so this silently
    stops covering that data for every user who has the preset. Publish it only on purpose, declaring each
    key: --allow-off us.example:name,email (or BD_ALLOW_OFF="us.example:name,email" for the pre-push hook)

Errors (exit status 1):
  - catalog.json: version, presets list, unique ids, path and url of every entry (url ends with the path)
  - every listed file exists, its id is the catalog id and its version equals the catalog presetVersion
  - required fields and types (id, version, name, description, patterns; name, regex, description,
    enabled in every pattern)
  - pattern names unique inside a preset: the app shows one row per pattern and uses the name as the
    Pseudonymize label, so patterns that belong together are one pattern with alternation
  - builtin keys among the detectors the app knows
Warnings: preset files not listed in the catalog, catalog name / description / tags different from the file,
a preset without builtin.
Regexes are not compiled here (Python's engine is not the app's NSRegularExpression): test them in Swift.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILTIN = {"email", "name", "address", "ip", "url", "amount", "accountNumber", "licensePlate", "barcode", "phone",
           "signature"}  # signature: handwritten signatures, BlurData 1.6.5 (older apps ignore unknown keys)
errors, warnings = [], []


def err(msg):
    errors.append(msg)


def published(path, base):
    """The preset as it is at `base` (what the apps download today), or None for a new preset."""
    try:
        out = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (base, path)], capture_output=True, check=True).stdout
        return json.loads(out)
    except (subprocess.CalledProcessError, ValueError, OSError):
        return None


def check_turned_off(entry, data, base, allowed):
    pid = entry["id"]
    old = published(entry.get("path", ""), base)
    before = (old or {}).get("builtin") or {}
    now = data.get("builtin") or {}
    off = sorted(k for k, v in now.items() if v is False and before.get(k) is not False and k not in allowed.get(pid, ()))
    if not off:
        return
    if old is None:
        err("%s: new preset turns off %s: whoever installs it stops having that data covered. If intended: --allow-off %s:%s"
            % (pid, ", ".join(off), pid, ",".join(off)))
    else:
        err("%s v%s: turns off %s, which v%s left on: every user who has it loses that detector on the next launch. If intended: --allow-off %s:%s"
            % (pid, data.get("version"), ", ".join(off), old.get("version"), pid, ",".join(off)))


def parse_args(argv):
    base, allowed = "origin/main", {}
    specs = [x for x in os.environ.get("BD_ALLOW_OFF", "").split() if x]
    i = 0
    while i < len(argv):
        if argv[i] == "--base" and i + 1 < len(argv):
            base = argv[i + 1]
            i += 2
        elif argv[i] == "--allow-off" and i + 1 < len(argv):
            specs.append(argv[i + 1])
            i += 2
        else:
            sys.exit("unknown argument %r (usage: check-presets.py [--base REF] [--allow-off ID:key,key ...])" % argv[i])
    for spec in specs:
        pid, _, keys = spec.partition(":")
        allowed.setdefault(pid, set()).update(k for k in keys.split(",") if k)
    return base, allowed


def check_preset(entry, data):
    pid = entry["id"]
    for key, typ in (("id", str), ("version", int), ("name", str), ("description", str), ("patterns", list)):
        if not isinstance(data.get(key), typ) or isinstance(data.get(key), bool) and typ is int:
            err("%s: field %s missing or not %s" % (pid, key, typ.__name__))
    if not isinstance(data.get("builtin"), dict):
        warnings.append("%s: no builtin object (the app keeps the user's detector switches)" % pid)
    if data.get("id") != pid:
        err("%s: file id is %r" % (pid, data.get("id")))
    if data.get("version") != entry.get("presetVersion"):
        err("%s: version %r but catalog presetVersion %r" % (pid, data.get("version"), entry.get("presetVersion")))
    seen = {}
    for i, p in enumerate(data.get("patterns") or []):
        for key, typ in (("name", str), ("regex", str), ("description", str), ("enabled", bool)):
            if not isinstance(p.get(key), typ):
                err("%s: pattern %d: field %s missing or not %s" % (pid, i, key, typ.__name__))
        name = p.get("name")
        if name in seen:
            err("%s: pattern name %r used twice (patterns %d and %d): merge them into one pattern" % (pid, name, seen[name], i))
        seen.setdefault(name, i)
        if isinstance(p.get("regex"), str) and not p["regex"].strip():
            err("%s: pattern %r has an empty regex" % (pid, name))
    for k, v in (data.get("builtin") or {}).items():
        if k not in BUILTIN:
            err("%s: unknown builtin key %r" % (pid, k))
        elif v is not None and not isinstance(v, bool):
            err("%s: builtin %s must be true, false or null" % (pid, k))
    for key in ("name", "emoji", "language", "country", "description", "tags"):
        if key in entry and entry.get(key) != data.get(key):
            warnings.append("%s: catalog %s differs from the file" % (pid, key))


def main():
    base, allowed = parse_args(sys.argv[1:])
    with open(os.path.join(ROOT, "catalog.json"), encoding="utf-8") as fh:
        cat = json.load(fh)
    if not isinstance(cat.get("version"), int):
        err("catalog: version missing or not an integer")
    entries = cat.get("presets")
    if not isinstance(entries, list):
        err("catalog: presets missing")
        entries = []
    ids, listed = set(), set()
    for e in entries:
        pid = e.get("id")
        if not isinstance(pid, str):
            err("catalog: entry without id")
            continue
        if pid in ids:
            err("catalog: id %s listed twice" % pid)
        ids.add(pid)
        for key in ("presetVersion", "name", "path", "url"):
            if key not in e:
                err("catalog: %s has no %s" % (pid, key))
        path = e.get("path", "")
        if not str(e.get("url", "")).endswith("/" + path):
            err("catalog: %s url does not end with its path" % pid)
        full = os.path.join(ROOT, path)
        listed.add(os.path.normpath(full))
        if not os.path.isfile(full):
            err("catalog: %s: file %s not found" % (pid, path))
            continue
        try:
            with open(full, encoding="utf-8") as fh:
                data = json.load(fh)
        except ValueError as x:
            err("%s: %s is not valid JSON (%s)" % (pid, path, x))
            continue
        check_preset(e, data)
        check_turned_off(e, data, base, allowed)
    for folder, _, files in os.walk(os.path.join(ROOT, "presets")):
        for f in files:
            full = os.path.normpath(os.path.join(folder, f))
            if f.endswith(".json") and full not in listed:
                warnings.append("presets/%s is not in catalog.json" % os.path.relpath(full, os.path.join(ROOT, "presets")))
    for w in warnings:
        print("warning: " + w)
    for e in errors:
        print("ERROR: " + e)
    print("catalog v%s, %d presets, %d errors, %d warnings (detectors compared with %s)"
          % (cat.get("version"), len(entries), len(errors), len(warnings), base))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
