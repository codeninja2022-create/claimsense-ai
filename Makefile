.PHONY: db-up migrate ingest test

db-up:
	docker compose up -d postgres

migrate:
	python -m db.migrate

ingest:
	python -m api.claimsense_api.ingest

test:
	PYTHONPATH=. python -m pytest -q
