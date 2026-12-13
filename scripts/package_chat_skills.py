"""Build portable ZIPs from the two published checks and nothing else."""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.0"
CHECKS = {
    "chat-memory-check": "memory_check.py",
    "reminder-retry-check": "retry_check.py",
}
INTRO = """# Orby Chat Memory and Reminder Checks

Test two common failures in chat assistants with synthetic or redacted data.
Use chat-memory-check for a private preference shared by mistake or restored
by an old write. Use reminder-retry-check for a timeout or a suspected second
send. Pick the check for the question. Each works independently.

Each script runs on its own with Python 3.11+ and the standard library.
Run it with demo for a synthetic report, sample for the corresponding JSON,
or check for a supplied trace. The examples contain deliberate faults.
"""


def files_for(name):
    folder = ROOT / "skills" / name
    names = ("SKILL.md", "agents/openai.yaml", "scripts/" + CHECKS[name])
    return {f"{name}/{part}": (folder / part).read_text(encoding="utf-8") for part in names}


def build(destination):
    destination.mkdir(parents=True, exist_ok=True)
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    combined = {"README.md": INTRO, "LICENSE.txt": license_text}
    packages = {}
    for name in CHECKS:
        files = files_for(name)
        packages[name] = {**files, f"{name}/LICENSE.txt": license_text}
        combined.update({"skills/" + key: value for key, value in files.items()})
    packages["orby-chat-checks"] = combined
    for label, files in packages.items():
        target = destination / f"{label}-{VERSION}.zip"
        with ZipFile(target, "x") as archive:
            for relative, content in sorted(files.items()):
                # Stable metadata and LF line endings across Windows and Linux.
                info = ZipInfo(relative)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, content.encode("utf-8"), compress_type=ZIP_DEFLATED)
        print(target.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="directory without previous ZIPs of this version")
    build(parser.parse_args().destination)
