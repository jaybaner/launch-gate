"""Redraws docs/demo.svg from the tool's real output on examples/support-bot."""
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import launch_gate as lg  # noqa: E402

COLORS = {"FAIL": "#ff7b72", "WARN": "#e3b341", "PASS": "#7ee787", "BROKEN": "#ff7b72", "kept": "#7ee787"}
text = lg.to_text(lg.audit(ROOT / "examples/support-bot"))
lines = ["$ launch-gate examples/support-bot"] + [l[2:] for l in text.splitlines() if "Fix:" not in l][1:-2]
W, LH, TOP = 760, 21, 58
H = TOP + LH * len(lines) + 14
out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
       'aria-label="launch-gate giving the example support bot a NO-GO verdict">',
       f'<rect width="{W}" height="{H}" rx="10" fill="#0d1117"/>',
       '<circle cx="22" cy="20" r="6" fill="#484f58"/><circle cx="42" cy="20" r="6" fill="#484f58"/><circle cx="62" cy="20" r="6" fill="#484f58"/>',
       '<g font-family="ui-monospace,SFMono-Regular,Menlo,Consolas,monospace" font-size="14" fill="#c9d1d9" xml:space="preserve">']
for i, l in enumerate(lines):
    y = TOP + i * LH
    first = l.split(" ")[0]
    if l.startswith("VERDICT"):
        out.append(f'<text x="22" y="{y}" fill="#ff7b72" font-weight="bold">{escape(l)}</text>')
    elif first in COLORS:
        out.append(f'<text x="22" y="{y}"><tspan fill="{COLORS[first]}" font-weight="bold">{first}</tspan>{escape(l[len(first):])}</text>')
    else:
        out.append(f'<text x="22" y="{y}"{" fill=" + chr(34) + "#8b949e" + chr(34) if l.startswith("   ") else ""}>{escape(l)}</text>')
(ROOT / "docs/demo.svg").write_text("\n".join(out + ["</g>", "</svg>", ""]), encoding="utf-8")
