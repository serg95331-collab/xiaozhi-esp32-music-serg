"""Provision a local Jamendo Client ID over the board's USB UART on first boot."""

import argparse
import re
import time
from pathlib import Path

import serial
from serial.tools.list_ports import comports

parser = argparse.ArgumentParser()
parser.add_argument("port")
parser.add_argument("--file", type=Path, default=Path(__file__).resolve().parents[2]
                    / "music-mcp" / "secrets" / "jamendo")
args = parser.parse_args()
if not any(p.device == args.port and (p.vid, p.pid) == (0x1A86, 0x55D3) for p in comports()):
    raise SystemExit("Expected bench CH343 on selected port")
client = args.file.read_bytes().strip()
if not re.fullmatch(rb"[a-fA-F0-9]{8}", client):
    raise SystemExit("Expected eight hexadecimal digits")
with serial.Serial(None, 115200, timeout=0.3, write_timeout=2) as port:
    port.dtr = False
    port.rts = False
    port.port = args.port
    port.open()
    port.rts = True
    time.sleep(0.15)
    port.rts = False
    sent = False
    end = time.monotonic() + 30
    while time.monotonic() < end:
        line = port.readline(512)
        if b"Jamendo: Search configured" in line:
            print("Jamendo already configured")
            break
        if b"Jamendo: USB setup ready" in line and not sent:
            port.write(b"\nJM:" + client + b"\n")
            sent = True
        if sent and b"Jamendo: USB setup saved" in line:
            print("Jamendo saved and verified in NVS")
            break
        if b"Jamendo: USB setup failed" in line:
            raise SystemExit("NVS write failed")
    else:
        raise SystemExit("No setup acknowledgement received")
