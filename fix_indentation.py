"""Final fix for indentation: rewrite the tail of each collector file."""
import pathlib, re

ROOT = pathlib.Path(r"D:\Projects\sports_collecting_platform")

FIXES = [
    ("sports/nrl/collector.py", [
        '    def _resolve_team_id(self, name: str):',
        '        normalized = normalize_team_name(name, "nrl").lower()',
        '        for tid, info in self._teams.items():',
        '            if normalized in info.get("name", "").lower():',
        '                return tid',
        '        return None',
        '',
        '    def _parse_match_detail(self, raw, match_id: str):',
        '        return {"external_id": match_id, "name": "", "participants": [], "status": "scheduled"}',
    ]),
    ("sports/afl/collector.py", [
        '    def _resolve_team_id(self, name: str):',
        '        normalized = normalize_team_name(name, "afl").lower()',
        '        for tid, info in self._teams.items():',
        '            if normalized in info.get("name", "").lower():',
        '                return tid',
        '        return None',
        '',
        '    def _parse_match_detail(self, raw, match_id: str):',
        '        return {"external_id": match_id, "name": "", "participants": [], "status": "scheduled"}',
    ]),
    ("sports/nascar/collector.py", [
        '    def _resolve_driver_id(self, name: str):',
        '        normalized = normalize_driver_name(name).lower()',
        '        for tid, info in self._drivers.items():',
        '            if normalized in info.get("name", "").lower():',
        '                return tid',
        '        return None',
        '',
        '    def _parse_race_detail(self, raw, race_id: str):',
        '        return {"external_id": race_id, "name": "", "participants": [], "status": "scheduled"}',
    ]),
    ("sports/fifa_worldcup/collector.py", [
        '    def _get_team_name(self, code: str):',
        '        return self._teams.get(code, {}).get("name", code)',
        '',
        '    def _parse_match_detail(self, raw, match_id: str):',
        '        return {"external_id": match_id, "name": "", "participants": [], "status": "scheduled"}',
        '',
        '    def setup_futures_markets(self):',
        '        pass',
    ]),
]

for rel_path, helpers in FIXES:
    p = ROOT / rel_path
    raw = p.read_text(encoding="utf-8-sig")  # handles BOM
    
    # Split into lines and find the last good line inside the class
    lines = raw.split("\n")
    
    # Walk backwards to find the last line that's inside the class body
    # (not a top-level constant and not an incorrectly indented helper)
    cut_at = len(lines)
    for i in range(len(lines) - 1, 0, -1):
        line = lines[i].rstrip("\r")
        if line.startswith("    def _") or line.startswith("        "):
            # Skip — these are helpers that were appended outside the class
            continue
        if re.match(r"^[A-Z][A-Z_]+_SPORT_CODE\s*=", line):
            continue
        if line == "":
            continue
        cut_at = i + 1
        break
    
    # Keep lines up to cut_at, then add helpers
    good_lines = lines[:cut_at]
    
    # Ensure the last non-empty line is inside the class
    # (strip trailing blank lines from the class end)
    while good_lines and good_lines[-1].rstrip("\r") == "":
        good_lines.pop()
    
    # Add one blank line before helpers
    good_lines.append("")
    
    # Add helpers
    good_lines.extend(helpers)
    
    result = "\n".join(good_lines) + "\n"
    p.write_text(result, encoding="utf-8")
    print(f"Fixed: {rel_path} (cut at line {cut_at}, +{len(helpers)} lines)")

print("\nAll files fixed.")
