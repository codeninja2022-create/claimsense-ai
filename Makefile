.PHONY: up down resume-stuck db-up migrate ingest report-relations api dossier corpus corpus-db check-policy-mappings test

# One command: Postgres, migrations + fixtures, API on :8000, dashboard on :5173.
up:
	docker compose up -d --build

down:
	docker compose down

resume-stuck:
	PYTHONPATH=. python -m claim_agents.orchestrator --resume-stuck

db-up:
	docker compose up -d postgres

migrate:
	python -m db.migrate

ingest:
	python -m api.claimsense_api.ingest

report-relations:
	PYTHONPATH=. python -m scripts.relationship_report

api:
	PYTHONPATH=. uvicorn api.claimsense_api.app:app --host 127.0.0.1 --port 8000

dossier:
	PYTHONPATH=. python -m dossier.cli --claim $(CLAIM) --as-of $(AS_OF)

corpus:
	PYTHONPATH=. python -m rag.ingest_corpus

corpus-db:
	PYTHONPATH=. python -m rag.postgres_corpus

check-policy-mappings:
	PYTHONPATH=. python -m scripts.check_policy_mappings

test:
	PYTHONPATH=. python -m pytest -q
