# Battlefield Buildflow

**[Open the Master Build Tracker](Buildflow.md)**

A production plan for an original high-definition 3D tactical wargame in Unreal Engine 5. Two players build fixed armies, deploy privately and fight in real time. The tracker connects design, art, animation, development, cinematics, balance, testing and release work. Decision D03 supersedes Unity references in earlier studies.

| Milestone | What it proves |
|---|---|
| Phases 1–3 | Reproducible setup, a small networked duel and an early art pipeline |
| Phases 4–7 | Commands, terrain, weapons, deployment and a counterable giant |
| Phases 8–9 | A complete 227-model battle and measured scaling limits |
| Phases 10–12 | Production content, balance, reliability and a release decision |

## Check live progress

Review [Buildflow.md](Buildflow.md) on main for the current state. With Python 3.9+ and a signed-in GitHub CLI, the read-only commands below report live phase totals and eligible work.

```text
python Tools/github_board.py --repo deanclifford1985-del/battlefield-buildflow status
python Tools/github_board.py --repo deanclifford1985-del/battlefield-buildflow ready
```

See the [operating instructions](AGENTS.md) and the master for claim, evidence and independent review steps. Public visibility grants read access. Only authorized contributors can commit changes. No production work is scheduled by opening this repository.

## Scope

This repository holds planning documents and coordination utilities. The playable project, production assets and private evidence stay separate. Benchmarks are proposed targets until measured in a build.
