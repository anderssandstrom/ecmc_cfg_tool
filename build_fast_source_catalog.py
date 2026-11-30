"""Generate Fast Capture EtherCAT suggestions from an ecmccfg checkout."""
import argparse
import json
import re
from pathlib import Path

from ecmc_hardware_database import MACRO, substitution_rows, uncomment


LINK_FIELD = re.compile(r'\bfield\s*\(\s*(?:INP|OUT)\s*,\s*"(@asyn[^"]+)"')
ENTRY_LINK = re.compile(r"/ec0\.s0\.([A-Za-z_][A-Za-z0-9_.]*)[?=]?$")


def expand(value, env):
    for _ in range(12):
        def resolve(match):
            key = match[1] or match[3]
            default = match[2] if match[1] else match[4]
            return env.get(key, default if default is not None else match[0])

        expanded = MACRO.sub(resolve, value)
        if expanded == value:
            break
        value = expanded
    return value


def build_catalog(root):
    db = Path(root) / "db"
    templates = {}
    for path in db.rglob("*.template"):
        links = LINK_FIELD.findall(uncomment(path.read_text(encoding="utf-8")))
        templates.setdefault(path.name, []).append(links)

    devices = {}
    for path in sorted(db.rglob("ecmc*.substitutions")):
        if path.parent.name in {"core", "generic", "legacy", "sequencer"}:
            continue
        entries = set()
        for template, macros in substitution_rows(path.read_text(encoding="utf-8")):
            matches = templates.get(template, ())
            if len(matches) != 1:
                continue
            env = dict(macros, MASTER_ID="0", SLAVE_POS="0")
            for link in matches[0]:
                link = expand(link, env)
                match = ENTRY_LINK.search(link)
                if match is None:
                    continue
                options = link[:match.start()].lower()
                if any(kind in options for kind in ("array", "int64", "asynoctet")):
                    continue
                entries.add(match[1])
        if entries:
            device = path.stem.removeprefix("ecmc")
            devices.setdefault(device, set()).update(entries)
    return {device: sorted(entries) for device, entries in sorted(devices.items())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ecmccfg", type=Path)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).with_name("ecmc_fast_source_catalog.json"))
    args = parser.parse_args()
    catalog = {"source_commit": args.source_commit, "entries": build_catalog(args.ecmccfg)}
    args.output.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
