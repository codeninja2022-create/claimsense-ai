ALTER TABLE policy_clauses DROP COLUMN embedding;
ALTER TABLE policy_clauses
    ADD COLUMN embedding vector(1536) NOT NULL
    DEFAULT (('[0' || repeat(',0', 1535) || ']')::vector(1536));
ALTER TABLE policy_clauses ALTER COLUMN embedding DROP DEFAULT;
