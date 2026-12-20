---
name: musedoctor
description: Inspect and safely maintain file-based AI agent memory (MEMORY.md and related files) with byte budgets, broken-reference and index-drift checks, verifiable overflow moves to detail files, an HTML diagnosis report, and an iPhone home-screen widget. Use when memory files grow past their budget, references break, or the user asks how full their agent memory is. Never deletes or rewrites memory automatically.
---

# musedoctor

Safe maintenance for file-based AI agent memory. Python 3 standard library
only — no dependencies, no API keys, no network except the explicit
`update-check` command.

Source and releases: https://github.com/yonetomo113/musedoctor

## Get the tool

Download `memory_doctor.py` from the latest release, or clone the repo:

```bash
git clone https://github.com/yonetomo113/musedoctor.git
cd musedoctor
python3 memory_doctor.py --version
```

## Safe workflow

1. Diagnose first (read-only):

   ```bash
   python3 memory_doctor.py check
   python3 memory_doctor.py stale
   ```

2. See it as a report (writes only the report file):

   ```bash
   python3 memory_doctor.py report
   ```

3. Plan any overflow move and show the plan to the user before writing:

   ```bash
   python3 memory_doctor.py overflow-plan --output overflow-plan.json
   python3 memory_doctor.py apply --plan overflow-plan.json          # preview
   python3 memory_doctor.py apply --plan overflow-plan.json --yes    # only after approval
   ```

## Rules

- Never run `apply`, `restore`, `repair`, or `unlock` with `--yes` without
  the user's explicit approval of the reviewed plan.
- Moving an item preserves its original text in a detail file with a
  SHA-256-verifiable reference; nothing is summarized or rewritten by AI.
- Stop other writers (other agents or editors) before any write command.
- If a check reports broken references, index drift, or orphans, report
  them as found; do not silently fix or delete them.
- Automatic updates are off by default. Only run `update-check` when the
  user asks.

## Optional: iPhone home-screen widget

`widget-status` writes the memory state as JSON and `widget-script`
generates a Scriptable script that shows usage, a meter, and detail/clear
buttons on the iPhone home screen (small and medium sizes). The clear
button only sends a request; the move itself still goes through the
reviewed plan above.
