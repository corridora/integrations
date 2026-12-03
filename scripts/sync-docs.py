#!/usr/bin/env python3
"""Mirror only registered example sources into the separate public docs checkout."""

import argparse
from pathlib import Path
import re
import shutil


EXAMPLES = {
    "node-express": {
        "guide": "public/ai/node-express.md",
        "files": ("setup.sh", "env.example", "agent/preload.cjs", "agent/package.json", "agent/package-lock.json"),
        "retired": ("app.cjs", "instrumentation.cjs", "logger.cjs", "verify.cjs", "package.json", "package-lock.json", "recipe.json"),
    },
    "python-fastapi": {
        "guide": "public/ai/python-fastapi.md",
        "files": ("setup.sh", "env.example", "agent/sitecustomize.py", "agent/requirements.txt"),
        "retired": ("app.py", "requirements.txt", "verify.py"),
    },
    "wordpress-php-apache": {
        "guide": "public/integrations/wordpress-php-apache/README.md",
        "files": ("setup.sh", "env.example", "agent/bootstrap.php", "agent/composer.json", "agent/composer.lock"),
        "retired": ("Dockerfile", "compose.yaml", "otel.ini", "composer.json", "composer.lock", "collector.yaml", "jaeger.yaml", "setup.php", "verify.php", "compose.corridora.yaml", "collector-corridora.yaml"),
    },
}
SHARED = ("lib/collection.py", "lib/collector-releases.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs-root", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="Report differences without changing files")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    docs = args.docs_root.resolve()
    if not (docs / "public/README.md").is_file():
        parser.error("--docs-root must name the existing corridora/docs checkout")

    pairs = [(repo / name, docs / "public/integrations" / name) for name in SHARED]
    retired = []
    for example, entry in EXAMPLES.items():
        source = repo / example
        retired.extend(docs / "public/integrations" / example / name for name in entry["retired"])
        readme = source / "README.md"
        for href in re.findall(r"\[[^\]\n]+\]\(([^\s)]+)\)", readme.read_text()):
            if not re.match(r"^(?:https?://|mailto:|#)", href):
                parser.error(f"{example}/README.md: use portable absolute documentation/download links: {href}")
        pairs.append((readme, docs / entry["guide"]))
        for filename in entry["files"]:
            pairs.append((source / filename, docs / "public/integrations" / example / filename))

    # Validate the complete allowlist before writing anything. No runtime files
    # such as .env, node_modules, .venv, or vendor are registered for publication.
    for source, target in pairs:
        source_links = any(p.is_symlink() for p in (source, *source.parents) if p.is_relative_to(repo))
        if source_links or not source.is_file():
            parser.error(f"Expected a regular source file: {source}")
        target_links = any(p.is_symlink() for p in (target, *target.parents) if p.is_relative_to(docs))
        if target_links or not target.resolve().is_relative_to(docs / "public"):
            parser.error(f"Unsafe public documentation target: {target}")

    for target in retired:
        target_links = any(p.is_symlink() for p in (target, *target.parents) if p.is_relative_to(docs))
        if target_links or not target.resolve().is_relative_to(docs / "public") or (target.exists() and not target.is_file()):
            parser.error(f"Unsafe retired documentation target: {target}")
    differences = []
    for target in retired:
        if target.exists():
            differences.append("retired " + str(target.relative_to(docs)))
            if not args.check:
                target.unlink()

    for source, target in pairs:
        if target.is_file() and source.read_bytes() == target.read_bytes():
            continue
        differences.append(str(target.relative_to(docs)))
        if not args.check:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    if args.check and differences:
        for path in differences:
            print(f"DIFF {path}")
        raise SystemExit(1)
    print(f"PASS: {len(pairs)} registered files {'match' if args.check else 'synced'}; all three README guides mirror docs exactly")


if __name__ == "__main__":
    main()
