CREATE TABLE embedding_meta (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    provider text NOT NULL,
    model text NOT NULL,
    dimensions integer NOT NULL,
    ingested_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO embedding_meta(singleton, provider, model, dimensions)
VALUES (true, 'unknown', 'unknown', 0);
