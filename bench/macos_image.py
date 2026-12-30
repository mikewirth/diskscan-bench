"""Untimed input checks for the dedicated APFS benchmark image."""
import os
import plistlib
import subprocess

import refwalk


def remount(path):
    """Flush the image by detaching it normally. Leave host caches alone."""
    image = os.path.realpath(os.environ["DSB_DMG"])
    if not os.environ.get("DSB_MNT"):
        raise RuntimeError("DSB_DMG requires DSB_MNT")
    mount = os.path.realpath(os.environ["DSB_MNT"])
    info = plistlib.loads(subprocess.check_output(["hdiutil", "info", "-plist"]))
    mounted = any(
        os.path.realpath(entity["mount-point"]) == mount
        for disk in info["images"] if disk.get("image-path") and os.path.realpath(disk["image-path"]) == image
        for entity in disk.get("system-entities", []) if entity.get("mount-point")
    )
    if not mounted or os.stat(path).st_dev != os.stat(mount).st_dev:
        raise RuntimeError(f"{path} must be on DSB_DMG mounted at DSB_MNT")
    subprocess.run(["hdiutil", "detach", mount, "-quiet"], check=True)
    subprocess.run(["hdiutil", "attach", image, "-mountpoint", mount, "-nobrowse",
                    "-noverify", "-noautofsck", "-owners", "on", "-quiet"], check=True)


def reference(path):
    # APFS can release excess blocks on the first unmount after writing.
    # Require the settled tree to survive another remount before any scanner.
    remount(path)
    ref = refwalk.walk(path, manifest=True, allocation_manifest=True)
    remount(path)
    verify(path, ref, "second setup remount")
    return ref


def verify(path, ref, stage):
    """Stop the run if the original tree or its allocation has changed."""
    current = refwalk.walk(path, manifest=True, allocation_manifest=True)
    if current != ref:
        changes = ", ".join(f"{key}: {value} -> {current[key]}" for key, value in ref.items()
                            if current[key] != value)
        raise RuntimeError(f"APFS input changed after {stage} on {path} ({changes})")
