"""Verify the pinned archive, minimal private patch, and upstream Chinese assets."""

from __future__ import annotations

import argparse
import ast
import difflib
import hashlib
import json
from pathlib import Path
import sys
import tarfile


# ECM 6.32.0 configures kde-modules/clang-format.cmake in the source root.
ECM_CLANG_FORMAT_SHA256 = "869ab3c38b2b66ccd0d8cff86273657935ff0b9f9f41715b8a64d92cca542305"


def po_translation(path: Path, wanted: str) -> str:
    entries = []
    current = {}
    field = None
    for line in path.read_text(encoding="utf-8-sig").splitlines() + [""]:
        if not line.strip():
            if current:
                entries.append(current)
            current, field = {}, None
        elif line.startswith("#"):
            continue
        elif line.startswith(("msgid ", "msgstr ")):
            field, value = line.split(" ", 1)
            current[field] = ast.literal_eval(value)
        elif line.startswith(chr(34)) and field:
            current[field] += ast.literal_eval(line)
        else:
            field = None
    return next((e.get("msgstr", "") for e in entries if e.get("msgid") == wanted), "")


def verify(root: Path) -> dict:
    manifest = json.loads((root / "source-manifest.json").read_text(encoding="utf-8-sig"))
    archive = root / manifest["archive_path"]
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != manifest["archive_sha256"]:
        raise ValueError("Source archive SHA-256 does not match the pinned manifest")
    source = root / manifest["source_directory"]
    changed = []
    known_files = set()
    original_main = None
    with tarfile.open(archive, "r:gz") as package:
        for member in package.getmembers():
            if not member.isfile():
                continue
            relative = Path(member.name).relative_to(manifest["source_directory"])
            known_files.add(relative.as_posix())
            original = package.extractfile(member).read()
            actual = (source / relative).read_bytes()
            if original != actual:
                changed.append(relative.as_posix())
            if relative.as_posix() == "app/main.cpp":
                original_main = original.decode("utf-8")
    extras = sorted(
        path.relative_to(source).as_posix()
        for path in source.rglob("*")
        if path.is_file() and path.relative_to(source).as_posix() not in known_files
    )
    generated = []
    style = source / ".clang-format"
    if ".clang-format" in extras and not style.is_symlink():
        normalized = style.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(normalized).hexdigest() == ECM_CLANG_FORMAT_SHA256:
            extras.remove(".clang-format")
            generated.append(".clang-format")
    if sorted(changed) != sorted(manifest["changed_files"]) or extras:
        raise ValueError(f"Unexpected source changes: changed={changed}, extras={extras}")
    main = (source / "app/main.cpp").read_text(encoding="utf-8")
    expected_patch = "".join(difflib.unified_diff(
        original_main.splitlines(keepends=True), main.splitlines(keepends=True),
        fromfile="a/app/main.cpp", tofile="b/app/main.cpp",
    ))
    patch = (root / manifest["patch_path"]).read_text(encoding="utf-8")
    if patch != expected_patch:
        raise ValueError("Exported patch differs from the actual source change")
    clipboard_path = source / "plugins/clipboard/kdeconnect_clipboard.json"
    metadata = json.loads(clipboard_path.read_text(encoding="utf-8"))["KPlugin"]
    chinese = {key: metadata[key] for key in ("Name[zh_CN]", "Description[zh_CN]")}
    if not all(chinese.values()):
        raise ValueError("Clipboard plugin Chinese metadata is missing")
    translations = {
        "Plugin Settings": po_translation(source / "po/zh_CN/kdeconnect-app.po", "Plugin Settings"),
    }
    if not all(translations.values()):
        raise ValueError("Expected Chinese GUI translation is missing")
    if not (source / "po/zh_CN/kdeconnect-plugins.po").is_file():
        raise ValueError("Chinese plugin translation catalog is missing")
    return {
        "status": "source_checks_passed",
        "version": manifest["version"],
        "archive_sha256": digest,
        "archive_files_compared": len(known_files),
        "changed_files": changed,
        "verified_generated_files": generated,
        "patch_matches_source": True,
        "clipboard_chinese_metadata": chinese,
        "gui_translation": translations,
        "runtime_build_and_installer_tested": False,
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = verify(args.root.resolve())
    result = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result + "\n", encoding="utf-8")
    print(result)
