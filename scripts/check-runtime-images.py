#!/usr/bin/env python3
"""Validate imageID evidence from a dev pod, including CRI implementations returning config digests."""
import json
import pathlib
import re
import sys

locked = json.loads(pathlib.Path(sys.argv[1]).read_text())
rows = pathlib.Path(sys.argv[2]).read_text().splitlines()
if not rows:
    raise SystemExit("no imageID evidence")
for row in rows:
    pod, image, image_id = row.split("\t")
    matches = re.findall(r"sha256:[a-f0-9]{64}", image_id)
    if image not in locked or not matches or matches[-1] not in locked[image].values():
        raise SystemExit(f"unexpected image identity on {pod}: {image} {image_id}")
print(f"verified {len(rows)} container image identities")
