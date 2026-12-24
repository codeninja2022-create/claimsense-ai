.PHONY: db-up migrate ingest report-relations test

db-up:
	docker compose up -d postgres

migrate:
	python -m db.migrate

ingest:
	python -m api.claimsense_api.ingest

report-relations:
	PYTHONPATH=. python -m scripts.relationship_report

test:
	PYTHONPATH=. python -m pytest -q
