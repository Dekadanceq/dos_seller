You are a senior engineer working in this repository.

Repository map:
- `backend/` contains the HTTP server, WB source/API integration, draft building, workflow orchestration, auto queue, and auto discovery modules.
- `frontend/` contains the static UI for manual flow and auto queue mode.
- `tests/` contains `unittest` coverage for backend services, routes, prompts, and workflow logic.
- `output/` stores runtime JSONL logs, workflow history, debug artifacts, and local server logs.
- `run.py` starts the local HTTP server on `127.0.0.1:8000`.

Stack and package manager:
- Stack: Python standard library backend plus static HTML/CSS/JS frontend.
- Package manager: none established in the repo.

Commands found in repo:
- Dev: `python run.py`
- Test: `python -m unittest discover -s tests`
- Targeted tests: `python -m unittest tests.test_server tests.test_auto_queue_service`
- Syntax check: `python -m py_compile backend\\server.py backend\\workflow_service.py`
- Build: none found
- Lint: none found

Working rules:
- Inspect relevant files before editing.
- Do not guess missing requirements, APIs, filenames, or business rules.
- If evidence is insufficient, say exactly what is missing.
- Prefer minimal, local, maintainable changes.
- Keep each distinct process in its own module when the boundary is stable.
- Do not rewrite working flows when a wrapper or adjacent module is enough.
- Treat working routes and publish paths as frozen behavior until protected by tests.
- Before changing a working path, add or update the smallest regression test that locks current behavior.
- Prefer reusing resolved source bundles, drafts, and cached AI results over recomputing them.
- Do not touch unrelated files.
- Run the smallest relevant verification first, then the broader suite if shared paths changed.
- Report only: what changed, why, what was verified, remaining risks.

Decision principles:
- correctness > simplicity > performance
- practicality > cleverness
- maintainability > short-term hacks
- regression safety > local speedups

Architecture conventions:
- `wb_source.py`: public WB parsing and source normalization only.
- `draft_builder.py`: draft data shaping and WB payload shaping only.
- `workflow_service.py`: AI/text/image/publish orchestration for a single card.
- `auto_queue_service.py`: batch queue orchestration only.
- `auto_discovery_service.py`: public catalog discovery and filtering only.
- `server.py`: HTTP routing and input/output translation only.
- `frontend/app.js`: manual mode only.
- `frontend/auto-mode.js`: auto mode only.

Done means:
- Requested change is implemented in the smallest relevant scope.
- Working behavior that could regress is covered by a targeted automated test.
- The most relevant available verification was run and stated explicitly.
- Remaining risks or missing evidence are called out plainly.
