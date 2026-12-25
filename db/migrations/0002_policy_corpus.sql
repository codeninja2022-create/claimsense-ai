CREATE TABLE policy_clauses (
    clause_id varchar NOT NULL PRIMARY KEY,
    policy_form text NOT NULL,
    edition text NOT NULL,
    section text NOT NULL,
    title text NOT NULL,
    kind text NOT NULL,
    coverage_lines text[] NOT NULL,
    text text NOT NULL,
    issued_from date NOT NULL,
    issued_to date,
    superseded_by varchar,
    embedding vector(128) NOT NULL,
    search_text tsvector NOT NULL,
    CONSTRAINT policy_clauses_kind_check CHECK (
        kind IN ('insuring_agreement', 'exclusion', 'condition', 'definition', 'limit')
    ),
    CONSTRAINT policy_clauses_issuance_check CHECK (issued_to IS NULL OR issued_to > issued_from)
);

CREATE INDEX policy_clauses_search_idx ON policy_clauses USING GIN (search_text);
