# Agent Steering Guide

This document defines general writing, scripting, and repository conventions for agents working in this repo. Do not add project-specific technical details here; architecture, configuration, and domain specifics belong in the code and documentation.

## Writing and Documentation

- **No em dashes**: Never use em dashes (`U+2014`) in guides, READMEs, UI strings, code comments, or commit messages. Use colons, commas, semicolons, parentheses, or separate sentences instead.
- **No LLM-isms**: Write like a normal, competent person. Skip throat-clearing introductions, recap outros, dramatic warnings, filler transitions, and restating what a command already makes obvious.
- **Match the audience**: Keep setup and developer docs terse and matter-of-fact; keep end-user operator docs plain, concrete, and scannable without talking down to the reader.
- **Single source of truth**: Put each procedure or checklist in one canonical place rather than repeating it across multiple pages.

## Scripts and Automation

- **Idempotent and self-healing**: Every script must be safe to run repeatedly, including after partial failures or repository updates. Re-running a script must converge to the target state without duplicating config blocks, accumulating backup files, or destroying existing user state unless explicitly requested.
- **Deterministic cleanup**: Clean up temporary files, sockets, and transient state via `EXIT` traps so interrupted or failed runs leave the host clean.
- **Validate before mutating**: Check privileges, flags, and required dependencies before changing system state. Reject unknown flags explicitly instead of falling through silently.
- **Offline tolerance**: Once dependencies or artifacts are installed/cached, re-running scripts offline should succeed instead of failing on optional network checks.
- **Headless by default**: Automate workflows end-to-end from the CLI wherever possible rather than requiring manual browser steps.

## Codebase Structure and Workflow

- **Hardware abstraction**: Refer to generic device roles first in orchestration logic and guides. Isolate model-specific logic inside dedicated hardware driver directories rather than scattering model assumptions across core scripts.
- **No parallel leftovers**: Maintain one canonical location for scripts and templates. Remove deprecated files and directories completely during refactors.
- **Docs and code in lockstep**: Update documentation in the same change whenever paths, flags, or workflows change.
- **Atomic commits**: When executing multi-step refactors, commit each logical step cleanly before starting the next.
