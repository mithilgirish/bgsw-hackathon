@AGENTS.md

# CLAUDE.md — Claude Code Operating Rules

Architecture, ownership and verification rules live in `AGENTS.md` (imported above) so every agent shares them. Only Claude-specific working habits belong here.

## 1. Scope
You may work on any block, depending on the session's task. In a dedicated worktree or with an assigned block, stay inside that block's paths.

## 2. Working Style
- Use Plan Mode (`Shift+Tab`) before multi-file changes; read only the files the task needs.
- Write direct, typed, maintainable code (Pydantic v2, strict TypeScript). Skip speculative helpers and redundant tests.
- Check `plan.md` §10 (priority tiers) before starting new work: finish P0 before P1.

## 3. Interview Defense Log
After a major milestone (ML pipeline, parser/LangGraph, guardrails, evidence graph UI), append to `docs/ARCHITECTURE.md`: **Choice**, **Alternative Rejected**, **Failure Mode**, **Measured Metric/Latency**. Record only measured numbers.
