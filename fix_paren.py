#!/usr/bin/env python3
"""Fix the broken paren in aria_agent.py rotation/app_trend block."""
import os
os.chdir("/var/www/aria-trading")

content = open("aria_agent.py", "r").read()

# Show current state
lines = content.split("\n")
for i, line in enumerate(lines):
    if "Rotation blockers" in line:
        print("Current state around rotation blockers:")
        for j in range(max(0, i-1), min(i+12, len(lines))):
            print(f"  {j+1}: {lines[j]}")
        break

# The problem: rotation log.info is missing closing ) before the app_trend if block
# Current state:
#   f"rotation: {_format_gate_leaders(gate_summary, 'rotation')}"
#   (blank line or nothing)
#   if app_trend_result.get("promoted"):
#   ...
#   )     <-- this extra ) was from the original rotation log.info

# Fix: add ) after rotation line, remove the extra ) after app_trend block
found = False
new_lines = []
i = 0
while i < len(lines):
    line = lines[i]
    # Find the rotation line that's missing its closing paren
    if '_format_gate_leaders(gate_summary,' in line and "'rotation')" in line:
        new_lines.append(line)
        # Check if next line is NOT a closing paren (which means it's missing)
        next_idx = i + 1
        while next_idx < len(lines) and lines[next_idx].strip() == "":
            next_idx += 1
        if next_idx < len(lines) and "app_trend_result" in lines[next_idx]:
            # Missing closing paren - add it
            new_lines.append("            )")
            print(f"Added missing ) after line {i+1}")
            found = True
            i += 1
            # Skip blank lines
            while i < len(lines) and lines[i].strip() == "":
                i += 1
            # Now process the app_trend block
            # Collect until we find the double )
            app_block = []
            while i < len(lines):
                if lines[i].strip() == ")" and i + 1 < len(lines) and lines[i+1].strip() == ")":
                    # Found double ) - keep only one
                    app_block.append(lines[i])
                    i += 2  # skip both, we only added one
                    print(f"Removed extra ) at line {i}")
                    break
                app_block.append(lines[i])
                i += 1
            new_lines.extend(app_block)
            continue
    new_lines.append(line)
    i += 1

if found:
    content = "\n".join(new_lines)
    open("aria_agent.py", "w").write(content)
    print("Fix applied successfully!")
    # Verify
    for i, line in enumerate(new_lines):
        if "Rotation blockers" in line:
            print("\nFixed state:")
            for j in range(max(0, i-1), min(i+12, len(new_lines))):
                print(f"  {j+1}: {new_lines[j]}")
            break
else:
    print("Could not find the pattern to fix!")
    # Try direct string replacement
    # Pattern: the line ends with '" followed by blank/app_trend instead of '")'
    import re
    # Find: rotation')}" followed eventually by "if app_trend" with a stray )
    pattern = r'''(f"rotation: \{_format_gate_leaders\(gate_summary, 'rotation'\)\}")\n\n        if app_trend_result\.get\("promoted"\):\n            log\.info\(\n                f"  APP_TREND active: \{', '\.join\(app_trend_result\['promoted'\]\)\} \| "\n                f"blocked: \{len\(app_trend_result\.get\('blocked', \[\]\)\)\}"\n            \)\n            \)'''

    replacement = r'''\1\n            )\n        if app_trend_result.get("promoted"):\n            log.info(\n                f"  APP_TREND active: {', '.join(app_trend_result['promoted'])} | "\n                f"blocked: {len(app_trend_result.get('blocked', []))}"\n            )'''

    new_content = re.sub(pattern, replacement, content)
    if new_content != content:
        open("aria_agent.py", "w").write(new_content)
        print("Fixed via regex replacement!")
    else:
        print("Regex also failed. Manual fix needed.")
