"""
Bluetooth speaker pairing.

Runs commands either locally (subprocess, when this app runs ON the Pi
itself — the normal deployed case) or over SSH (when developing/testing
this app from another machine on the network). Toggle with BT_LOCAL=1.

Audio stack on this Pi is PipeWire + WirePlumber (confirmed via `which`),
so the "set as output" step uses `wpctl`, not `pactl`.
"""

import os
import re
import subprocess

LOCAL = os.environ.get("BT_LOCAL", "0") == "1"
PI_HOST = os.environ.get("PI_HOST", "raspberrypi.local")
PI_SSH_USER = os.environ.get("PI_SSH_USER", "tom")
PI_SSH_PASSWORD = os.environ.get("PI_SSH_PASSWORD", "")

DEVICE_RE = re.compile(r"Device\s+([0-9A-Fa-f:]{17})\s+(.*)")


class _Session:
    """Runs a batch of shell commands, locally or over one shared SSH connection."""

    def __init__(self):
        self.c = None
        if not LOCAL:
            import paramiko
            self.c = paramiko.SSHClient()
            self.c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            self.c.connect(PI_HOST, username=PI_SSH_USER, password=PI_SSH_PASSWORD, timeout=10)

    def run(self, cmd, timeout=15):
        if LOCAL:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
            return r.stdout, r.stderr
        _, stdout, stderr = self.c.exec_command(cmd, timeout=timeout)
        return stdout.read().decode(errors="replace"), stderr.read().decode(errors="replace")

    def close(self):
        if self.c:
            self.c.close()


def scan(duration=8):
    """Power on the adapter, scan for `duration` seconds, return known devices."""
    s = _Session()
    try:
        s.run("bluetoothctl power on")
        s.run("bluetoothctl agent on")
        s.run("bluetoothctl default-agent")
        # bluetoothctl's "scan on" streams forever in interactive mode; `timeout`
        # just kills it after `duration`s, but discovered devices stay cached
        # in `bluetoothctl devices` regardless.
        s.run("timeout %d bluetoothctl scan on" % duration, timeout=duration + 5)
        out, _ = s.run("bluetoothctl devices")
        devices = []
        for line in out.splitlines():
            m = DEVICE_RE.match(line.strip())
            if m:
                devices.append({"mac": m.group(1), "name": m.group(2).strip()})
        return devices
    finally:
        s.close()


def _find_sink_node(s, mac):
    """Best-effort: find the wpctl node id for a just-connected bluez sink."""
    out, _ = s.run("wpctl status")
    for line in out.splitlines():
        if "bluez" in line.lower():
            m = re.search(r"(\d+)\.\s", line)
            if m:
                return m.group(1)
    return None


def pair(mac):
    """pair -> trust -> connect, then try to set it as the default audio sink."""
    s = _Session()
    try:
        log = []
        for cmd in (
            "bluetoothctl pair %s" % mac,
            "bluetoothctl trust %s" % mac,
            "bluetoothctl connect %s" % mac,
        ):
            out, err = s.run(cmd, timeout=20)
            log.append((out.strip() or err.strip() or cmd))

        node = _find_sink_node(s, mac)
        if node:
            s.run("wpctl set-default %s" % node)
            log.append("set as default audio output (wpctl node %s)" % node)
        else:
            log.append(
                "paired/connected, but couldn't auto-detect the PipeWire sink "
                "node — run `wpctl status` on the Pi and `wpctl set-default <id>` "
                "manually if audio doesn't come out of it"
            )
        return True, "\n".join(log)
    finally:
        s.close()
