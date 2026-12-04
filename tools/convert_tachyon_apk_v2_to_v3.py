#!/usr/bin/env python3
"""Convert Tachyon's legacy APKv2 archive to OpenWrt 25.12 APKv3 via apk mkpkg."""
from __future__ import annotations
import argparse
import gzip
import io
import os
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import zlib


def split_gzip_members(blob: bytes) -> tuple[bytes, bytes]:
    dec1 = zlib.decompressobj(16 + zlib.MAX_WBITS)
    control = dec1.decompress(blob) + dec1.flush()
    rest = dec1.unused_data
    if not rest:
        raise ValueError("APK v2 must contain two concatenated gzip members; data member is missing")
    dec2 = zlib.decompressobj(16 + zlib.MAX_WBITS)
    data = dec2.decompress(rest) + dec2.flush()
    if dec2.unused_data:
        raise ValueError("Unexpected trailing bytes after APK v2 data gzip member")
    return control, data


def read_control(control_tar: bytes) -> tuple[dict[str, str], dict[str, bytes]]:
    info: dict[str, str] = {}
    scripts: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(control_tar), mode="r:") as tf:
        for member in tf.getmembers():
            f = tf.extractfile(member)
            if f is None:
                continue
            payload = f.read()
            name = pathlib.PurePosixPath(member.name).name
            if name == ".PKGINFO":
                for line in payload.decode("utf-8", "replace").splitlines():
                    if not line or line.startswith("#") or " = " not in line:
                        continue
                    k, v = line.split(" = ", 1)
                    info[k.strip()] = v.strip()
            elif name in {".pre-install", ".pre-upgrade", ".post-install", ".post-upgrade", ".pre-deinstall", ".post-deinstall", ".trigger"}:
                scripts[name[1:]] = payload
    if info.get("pkgname") != "tachyon":
        raise ValueError(f"Expected pkgname=tachyon, got {info.get('pkgname')!r}")
    required = ("pkgver", "arch", "pkgdesc")
    missing = [k for k in required if not info.get(k)]
    if missing:
        raise ValueError("Missing required .PKGINFO fields: " + ", ".join(missing))
    return info, scripts


def extract_data(data_tar: bytes, root: pathlib.Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(data_tar), mode="r:") as tf:
        for member in tf.getmembers():
            name = member.name.removeprefix("./")
            target = (root / name).resolve()
            if not target.is_relative_to(root.resolve()):
                raise ValueError(f"Unsafe path in APK payload: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.issym() or member.islnk():
                target.parent.mkdir(parents=True, exist_ok=True)
                if member.issym():
                    os.symlink(member.linkname, target)
                else:
                    link_target = (root / member.linkname).resolve()
                    if not link_target.is_relative_to(root.resolve()):
                        raise ValueError(f"Unsafe hardlink in APK payload: {member.name}")
                    os.link(link_target, target)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    raise ValueError(f"Cannot read APK payload file: {member.name}")
                with target.open("wb") as out:
                    shutil.copyfileobj(src, out)
                target.chmod(member.mode & 0o777)
            else:
                raise ValueError(f"Unsupported APK payload entry: {member.name} ({member.type!r})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apk", required=True)
    ap.add_argument("--apk-tool", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    raw = pathlib.Path(args.apk).read_bytes()
    if raw.startswith(b"ADB"):
        shutil.copy2(args.apk, args.output)
        print("Input is already APKv3 (ADB); copied unchanged")
        return
    if not raw.startswith(b"\x1f\x8b"):
        raise SystemExit("Input is neither APKv2 gzip nor APKv3 ADB format")

    control_tar, data_tar = split_gzip_members(raw)
    info, scripts = read_control(control_tar)
    with tempfile.TemporaryDirectory(prefix="tachyon-apkv3-") as td:
        root = pathlib.Path(td) / "root"
        root.mkdir()
        extract_data(data_tar, root)

        cmd = [
            args.apk_tool, "mkpkg",
            "--info", f"name:{info['pkgname']}",
            "--info", f"version:{info['pkgver']}",
            "--info", f"arch:{info['arch']}",
            "--info", f"description:{info['pkgdesc']}",
            "--files", str(root),
            "--output", args.output,
        ]
        for key in ("license", "url", "maintainer", "origin"):
            if info.get(key):
                cmd[2:2] = ["--info", f"{key}:{info[key]}"]
        for key in ("replaces", "provides", "depends", "install_if", "provider-priority"):
            if info.get(key):
                cmd[2:2] = ["--info", f"{key}:{info[key]}"]
        script_map = {
            "pre-install": "pre-install", "pre-upgrade": "pre-upgrade",
            "post-install": "post-install", "post-upgrade": "post-upgrade",
            "pre-deinstall": "pre-deinstall", "post-deinstall": "post-deinstall",
            "trigger": "trigger",
        }
        script_dir = pathlib.Path(td) / "scripts"
        script_dir.mkdir()
        for old_name, new_name in script_map.items():
            payload = scripts.get(old_name)
            if payload is None:
                continue
            path = script_dir / old_name
            path.write_bytes(payload)
            path.chmod(0o755)
            cmd.extend(["--script", f"{new_name}:{path}"])

        print("Converting APKv2 -> APKv3 with:", " ".join(cmd[:8]), "...")
        subprocess.run(cmd, check=True)

    out = pathlib.Path(args.output).read_bytes()
    if not out.startswith(b"ADB"):
        raise SystemExit("apk mkpkg did not produce an APKv3 ADB package")
    print(f"Created APKv3: {args.output} ({len(out)} bytes), package={info['pkgname']} version={info['pkgver']} arch={info['arch']}")


if __name__ == "__main__":
    main()
