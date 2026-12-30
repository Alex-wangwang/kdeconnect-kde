"""Bootstrap a pinned MSVC 2022 Craft toolchain using the official installer."""

from __future__ import annotations

import argparse
import configparser
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
import zipfile


BOOTSTRAP_BUILD_TYPE = "RelWithDebInfo"


def read_ini(path: Path) -> configparser.ConfigParser:
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str
    config.read(path, encoding="utf-8")
    return config


def write_ini(config: configparser.ConfigParser, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as output:
        config.write(output)


def prepare_archive(root: Path, item: dict) -> Path:
    archive = root / item["archive_path"]
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        temporary = archive.with_suffix(".part")
        try:
            with urllib.request.urlopen(item["archive_url"], timeout=60) as response:
                temporary.write_bytes(response.read())
            temporary.replace(archive)
        finally:
            temporary.unlink(missing_ok=True)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != item["archive_sha256"]:
        raise RuntimeError(f"Toolchain archive hash mismatch: {archive.name}")
    destination = root / "artifacts/toolchain"
    destination.mkdir(parents=True, exist_ok=True)
    name = item["repository"].split("/")[1] + "-" + item["revision"]
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            path = destination / entry.filename
            if not path.resolve().is_relative_to((destination / name).resolve()):
                raise RuntimeError("Unexpected toolchain archive path")
            if entry.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            elif path.exists():
                if path.read_bytes() != bundle.read(entry):
                    raise RuntimeError(f"Prepared toolchain file changed: {entry.filename}")
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bundle.read(entry))
    return destination / name


def verify_cache(manifest: dict) -> dict:
    if not manifest["cache_manifest_url"].endswith(f"/{BOOTSTRAP_BUILD_TYPE}/manifest.json"):
        raise RuntimeError("Cache preflight and Craft bootstrap build types differ")
    with urllib.request.urlopen(manifest["cache_manifest_url"], timeout=60) as response:
        cache = json.load(response)
    packages = cache["packages"][manifest["abi"]]
    gettext = next(package for package in packages if package["name"] == "libs/gettext")
    if not any(
        build["version"] == "1.0-2" and build["config"]["buildType"] == BOOTSTRAP_BUILD_TYPE
        and "Binary" in build["files"] for build in gettext["build"]
    ):
        raise RuntimeError("The pinned MSVC 2022 cache no longer contains gettext 1.0-2")
    return {
        "url": manifest["cache_manifest_url"],
        "abi": manifest["abi"],
        "build_type": BOOTSTRAP_BUILD_TYPE,
        "version": manifest["cache_version"],
        "gettext_1_0_2_available": True,
        "cache_date": cache.get("date"),
    }


def verify_revisions(craft_root: Path, manifest: dict) -> dict:
    repositories = {
        "core": craft_root / "craft",
        "kde_blueprints": craft_root / "etc/blueprints/locations/craft-blueprints-kde",
    }
    revisions = {}
    for key, directory in repositories.items():
        result = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True, timeout=30,
        ).stdout.strip()
        if result != manifest[key]["revision"]:
            raise RuntimeError(f"Unexpected installed {key} revision: {result}")
        revisions[key] = result
    pins = read_ini(craft_root / "etc/BlueprintSettings.ini")
    for package, key in [("craft/craft-core", "core"), ("craft/craft-blueprints-kde", "kde_blueprints")]:
        if pins.get(package, "revision") != manifest[key]["revision"]:
            raise RuntimeError(f"Persistent revision pin is missing: {package}")
    return revisions


def configure_local_target(craft_root: Path, source_manifest: dict) -> str:
    directory = craft_root / "etc/blueprints/locations/craft-blueprints-kde/kde/applications/kdeconnect-kde"
    if not (directory / "kdeconnect-kde.py").is_file():
        raise RuntimeError("The pinned KDE Connect blueprint is missing")
    target = directory / "version.ini"
    if target.exists():
        raise RuntimeError("Refusing to replace an existing per-package version.ini")
    config = configparser.ConfigParser(interpolation=None)
    config["General"] = {
        "include": "../../version.ini",
        "tarballs": source_manifest["version"],
        "defaulttarget": source_manifest["version"],
        "tarballUrl": source_manifest["archive_url"],
        "tarballInstallSrc": source_manifest["source_directory"],
    }
    write_ini(config, target)
    return target.relative_to(craft_root).as_posix()


def bootstrap(craft_root: Path, source: Path, manifest: dict, source_manifest: dict) -> dict:
    if os.name != "nt":
        raise RuntimeError("Craft installation requires Windows")
    if craft_root.exists():
        raise RuntimeError("Refusing to install into an existing CraftRoot")
    spec = importlib.util.spec_from_file_location("pinned_craft_bootstrap", source / "setup/CraftBootstrap.py")
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    original_write = module.CraftBootstrap.writeSettings

    def write_settings_with_pins(instance):
        # Android SDK variables on Windows runners can select MinSizeRel.
        instance.setSettingsValue("Compile", "BuildType", BOOTSTRAP_BUILD_TYPE)
        original_write(instance)
        settings = read_ini(craft_root / "etc/CraftSettings.ini")
        if settings.get("General", "ABI") != manifest["abi"] or settings.get("Compile", "BuildType") != BOOTSTRAP_BUILD_TYPE:
            raise RuntimeError("Craft bootstrap settings do not match the verified Windows cache")
        print(f"Craft bootstrap cache: {manifest['abi']} / {BOOTSTRAP_BUILD_TYPE}", flush=True)
        pins = read_ini(craft_root / "etc/BlueprintSettings.ini")
        for package, key in [("craft/craft-core", "core"), ("craft/craft-blueprints-kde", "kde_blueprints")]:
            if not pins.has_section(package):
                pins.add_section(package)
            pins[package]["revision"] = manifest[key]["revision"]
        write_ini(pins, craft_root / "etc/BlueprintSettings.ini")

    module.CraftBootstrap.writeSettings = write_settings_with_pins
    module.args = argparse.Namespace(
        prefix=str(craft_root), branch="master", dry_run=None,
        localDev=str(source), use_defaults=True, verbose=False,
    )
    module.setUp(module.args)
    revisions = verify_revisions(craft_root, manifest)
    settings = read_ini(craft_root / "etc/CraftSettings.ini")
    if settings.get("General", "ABI") != manifest["abi"]:
        raise RuntimeError("Craft was installed with an unexpected ABI")
    core_settings = read_ini(craft_root / "craft/etc/CraftCoreSettings.ini")
    if core_settings.get("Packager", "CacheVersion") != manifest["cache_version"]:
        raise RuntimeError("Installed Craft cache version does not match the manifest")
    local_target = configure_local_target(craft_root, source_manifest)
    return {
        "installed_revisions": revisions,
        "persistent_revision_pins_verified": True,
        "local_target_config": local_target,
        "local_target_version": source_manifest["version"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--craft-root", type=Path)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = json.loads((root / "toolchain-manifest.json").read_text(encoding="utf-8"))
    source_manifest = json.loads((root / "source-manifest.json").read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1 or source_manifest["version"] != "26.12.0":
        raise RuntimeError("Unexpected toolchain/source manifest version")
    if not args.prepare_only and args.craft_root is None:
        parser.error("--craft-root is required unless --prepare-only is used")
    prepared = {key: prepare_archive(root, manifest[key]) for key in ("core", "kde_blueprints")}
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "prepare_only": args.prepare_only,
        "archives_verified": {key: manifest[key] for key in prepared},
        "cache": verify_cache(manifest),
        "toolchain_installed": False,
    }
    if not args.prepare_only:
        report.update(bootstrap(args.craft_root.resolve(), prepared["core"], manifest, source_manifest))
        report["toolchain_installed"] = True
    folder = root / ("artifacts/toolchain" if args.prepare_only else "artifacts/windows")
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / "toolchain-verification.json"
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
