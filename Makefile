.PHONY: db-up migrate ingest report-relations api test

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

test:
	PYTHONPATH=. python -m pytest -q
