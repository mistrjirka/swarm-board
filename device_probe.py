"""Read-only device probe. Sent over stdin to an operator-configured host."""

import json
import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET


def nvidia(index):
    xml = subprocess.check_output(
        ["nvidia-smi", "-i", str(index), "-q", "-x"], timeout=8
    )
    gpu = ET.fromstring(xml).find("gpu")
    if gpu is None:
        raise ValueError("No matching GPU")

    def metric(key):
        try:
            return int(gpu.findtext(key, "").split()[0])
        except (ValueError, IndexError):
            return None

    ps = gpu.find("processes")
    desktop = {"kwin_wayland", "Xwayland", "gnome-shell", "Xorg", "plasmashell"}
    processes = None
    if ps is not None and (ps.text or "").strip() != "N/A":
        processes = sum(
            Path(p.findtext("process_name", "")).name not in desktop
            for p in ps.findall("process_info")
        )
    return [
        gpu.findtext("product_name"),
        metric("fb_memory_usage/free"),
        metric("fb_memory_usage/total"),
        metric("utilization/gpu_util"),
        processes,
    ]


def amd(pci_id, devices=Path("/sys/bus/pci/devices")):
    # PCI IDs avoid unstable card numbers. Refuse ambiguous matches.
    matches = [
        p
        for p in devices.iterdir()
        if p.joinpath("gpu_busy_percent").is_file()
        and p.joinpath("vendor").read_text().strip() == "0x1002"
        and p.joinpath("device").read_text().strip() == pci_id
    ]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching AMD device")
    gpu = matches[0]
    busy = int((gpu / "gpu_busy_percent").read_text())
    total = used = None
    try:
        total = int((gpu / "mem_info_vram_total").read_text())
        used = int((gpu / "mem_info_vram_used").read_text())
    except (OSError, ValueError):
        return [pci_id, None, None, busy, None]
    return [pci_id, max(0, total - used) >> 20, total >> 20, busy, None]


def lock_state(lock_file):
    if not lock_file:
        return None
    try:
        st = (Path.home() / lock_file).stat()
        key = (os.major(st.st_dev), os.minor(st.st_dev), st.st_ino)
        for line in Path("/proc/locks").read_text().splitlines():
            for field in line.split():
                if field.count(":") == 2:
                    a, b, i = field.split(":")
                    if (int(a, 16), int(b, 16), int(i)) == key:
                        return True
    except (OSError, ValueError):
        return None
    return False


def report(index, lock_file, amd_id):
    metrics = amd(amd_id) if amd_id else nvidia(index)
    print(json.dumps([*metrics, lock_state(lock_file)]))
