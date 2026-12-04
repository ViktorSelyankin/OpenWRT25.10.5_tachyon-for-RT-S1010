#!/usr/bin/env python3
"""Convert Tachyon's legacy APKv2 (concatenated gzip tar streams) to APKv3.

Uses the exact apk-tools binary shipped inside the OpenWrt 25.12 ImageBuilder.
The package payload and lifecycle scripts are preserved; APKv3 metadata is
recreated through `apk mkpkg` rather than editing the binary container.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import zlib


def split_gzip_members(blob: bytes) -> tuple[bytes, bytes]:
    """Return decompressed control and data members from the APKv2 stream."""
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    control = dec.decompress(blob)
    control += dec.flush()
    rest = dec.unused_data
    if not rest:
        raise ValueError("APKv2 has no second gzip member (data payload)")
    dec2 = zlib.decompressobj(16 + zlib.MAX_WBITS)
    data = dec2.decompress(rest)
    data += dec2.flush()
    if dec2.unused_data:
        raise ValueError("Unexpected trailing bytes after APKv2 data member")
    return control, data


def read_tar_members(raw: bytes) -> dict[str, tuple[bytes, int, str]]:
    result: dict[str, tuple[bytes, int, str]] = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tf:
        for m in tf.getmembers():
            name = m.name.removeprefix("./").lstrip("/")
            if not name or name in (".", "./"):
                continue
            if name.startswith("../") or "/../" in name:
                raise ValueError(f"Unsafe path in package tar: {m.name}")
            if m.isdir():
                result[name.rstrip("/") + "/"] = (b"", m.mode, "dir")
            elif m.isfile():
                f = tf.extractfile(m)
                if f is None:
                    raise ValueError(f"Cannot read tar member: {m.name}")
                result[name] = (f.read(), m.mode, "file")
            elif m.issym():
                result[name] = (m.linkname.encode(), m.mode, "symlink")
            elif m.islnk():
                # Hard links are not expected in this package; refuse rather
                # than silently changing package semantics.
                raise ValueError(f"Hard link not supported in package: {m.name}")
            else:
                raise ValueError(f"Unsupported tar entry type: {m.name}")
    return result


def parse_pkginfo(raw: bytes) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in raw.decode("utf-8", "replace").splitlines():
        if not line or line.startswith("#") or " = " not in line:
            continue
        key, value = line.split(" = ", 1)
        if key in info:
            info[key] += "\n" + value
        else:
            info[key] = value
    required = ("pkgname", "pkgver", "pkgdesc", "arch")
    missing = [k for k in required if not info.get(k)]
    if missing:
        raise ValueError("Missing .PKGINFO fields: " + ", ".join(missing))
    return info


def safe_name(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9+_.-]+", value):
        raise ValueError(f"Unsafe APK metadata value: {value!r}")
    return value


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--apk", required=True)
    ap.add_argument("--audit", required=True)
    args = ap.parse_args()

    src = Path(args.input)
    out = Path(args.output)
    apk = Path(args.apk)
    audit = Path(args.audit)
    blob = src.read_bytes()
    control_raw, data_raw = split_gzip_members(blob)
    control = read_tar_members(control_raw)
    data = read_tar_members(data_raw)

    if ".PKGINFO" not in control:
        raise ValueError("APKv2 control stream does not contain .PKGINFO")
    info = parse_pkginfo(control[".PKGINFO"][0])
    if info["pkgname"] != "tachyon":
        raise ValueError(f"Unexpected package name: {info['pkgname']}")

    with tempfile.TemporaryDirectory(prefix="tachyon-apkv3-") as td:
        root = Path(td) / "root"
        root.mkdir()
        for name, (payload, mode, kind) in data.items():
            dest = root / name
            # Re-check resolved path to prevent traversal through crafted paths.
            if root.resolve() not in dest.resolve().parents and dest.resolve() != root.resolve():
                raise ValueError(f"Package path escapes staging root: {name}")
            if kind == "dir":
                dest.mkdir(parents=True, exist_ok=True)
            elif kind == "file":
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)
                dest.chmod(mode & 0o777)
            elif kind == "symlink":
                dest.parent.mkdir(parents=True, exist_ok=True)
                target = payload.decode()
                if os.path.isabs(target):
                    raise ValueError(f"Absolute symlink not supported: {name} -> {target}")
                os.symlink(target, dest)

        # Map APKv2 lifecycle scripts to apk-tools 3 script types.
        script_map = {
            ".pre-install": "pre-install",
            ".pre-upgrade": "pre-upgrade",
            ".post-install": "post-install",
            ".post-upgrade": "post-upgrade",
            ".pre-deinstall": "pre-deinstall",
            ".post-deinstall": "post-deinstall",
        }
        script_paths: list[tuple[str, Path]] = []
        for member, script_type in script_map.items():
            if member in control:
                script_path = Path(td) / member.lstrip(".")
                script_path.write_bytes(control[member][0])
                script_path.chmod(0o755)
                script_paths.append((script_type, script_path))

        cmd = [
            str(apk), "mkpkg",
            "--info", f"name:{safe_name(info['pkgname'])}",
            "--info", f"version:{safe_name(info['pkgver'])}",
            "--info", f"description:{info['pkgdesc'].replace(chr(10), ' ')}",
            "--info", f"arch:{'noarch' if info['arch'] in ('noarch', 'all') else safe_name(info['arch'])}",
            "--files", str(root),
            "--output", str(out),
        ]
        if info.get("license"):
            cmd += ["--info", f"license:{info['license']}"]
        if info.get("url"):
            cmd += ["--info", f"url:{info['url']}"]
        if info.get("packager"):
            cmd += ["--info", f"maintainer:{info['packager']}"]
        if info.get("origin"):
            cmd += ["--info", f"origin:{info['origin']}"]
        for replacement in info.get("replaces", "").splitlines():
            if replacement.strip():
                cmd += ["--info", f"replaces:{safe_name(replacement.strip())}"]
        for script_type, script_path in script_paths:
            cmd += ["--script", f"{script_type}:{script_path}"]

        proc = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if proc.returncode:
            raise RuntimeError(f"apk mkpkg failed ({proc.returncode}):\n{proc.stdout}")
        if not out.is_file() or out.stat().st_size == 0:
            raise RuntimeError("apk mkpkg did not produce an output package")

    report = {
        "source": str(src),
        "source_sha256": hashlib.sha256(blob).hexdigest(),
        "source_format": "APKv2 (two concatenated gzip-compressed tar streams)",
        "output": str(out),
        "output_size": out.stat().st_size,
        "output_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
        "apk_tools": str(apk),
        "package": info,
        "payload_file_count": sum(1 for _, (_, _, kind) in data.items() if kind == "file"),
        "payload_dir_count": sum(1 for _, (_, _, kind) in data.items() if kind == "dir"),
        "scripts": [kind for kind, _ in script_paths],
        "mkpkg_command": cmd,
        "mkpkg_output": proc.stdout,
    }
    audit.parent.mkdir(parents=True, exist_ok=True)
    audit.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
