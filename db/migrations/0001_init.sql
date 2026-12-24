CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE vehicles (
    vin varchar(17) PRIMARY KEY,
    vehicle_year integer NOT NULL,
    vehicle_make text NOT NULL,
    vehicle_model text NOT NULL,
    vehicle_acv_usd numeric(12,2) NOT NULL,
    CONSTRAINT vehicles_vin_check CHECK (vin ~ '^[A-HJ-NPR-Z0-9]{17}$'),
    CONSTRAINT vehicles_year_check CHECK (vehicle_year BETWEEN 1990 AND 2030),
    CONSTRAINT vehicles_acv_check CHECK (vehicle_acv_usd >= 0)
);

CREATE TABLE policy_forms (
    form_id text NOT NULL,
    edition text NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    PRIMARY KEY (form_id, edition),
    CONSTRAINT policy_forms_term_check CHECK (effective_to IS NULL OR effective_to > effective_from)
);

CREATE TABLE users (
    user_id text PRIMARY KEY,
    roles text[] NOT NULL,
    licensed boolean NOT NULL,
    cognito_sub text UNIQUE,
    CONSTRAINT users_id_check CHECK (user_id ~ '^[a-z][a-z0-9_.-]{1,63}$'),
    CONSTRAINT users_roles_check CHECK (cardinality(roles) > 0)
);

CREATE TABLE policies (
    policy_id varchar NOT NULL PRIMARY KEY,
    vin varchar(17) NOT NULL,
    form_id text NOT NULL,
    edition text NOT NULL,
    holder_first text NOT NULL,
    holder_last text NOT NULL,
    vehicle_acv_usd numeric(12,2) NOT NULL,
    coverage_type text NOT NULL,
    collision_coverage boolean NOT NULL,
    comprehensive_coverage boolean NOT NULL,
    collision_deductible_usd numeric(12,2),
    comprehensive_deductible_usd numeric(12,2),
    liability_limit text NOT NULL,
    medpay_limit_usd numeric(12,2) NOT NULL,
    policy_status text NOT NULL,
    policy_start date NOT NULL,
    policy_end date NOT NULL,
    CONSTRAINT policies_policy_id_check CHECK (policy_id ~ '^POL-TXA-[0-9]{5}$'),
    CONSTRAINT policies_vehicle_fk FOREIGN KEY (vin) REFERENCES vehicles(vin),
    CONSTRAINT policies_form_fk FOREIGN KEY (form_id, edition)
        REFERENCES policy_forms(form_id, edition),
    CONSTRAINT policies_policy_vehicle_unique UNIQUE (policy_id, vin),
    CONSTRAINT policies_acv_check CHECK (vehicle_acv_usd >= 0),
    CONSTRAINT policies_collision_deductible_check CHECK (
        (collision_coverage AND collision_deductible_usd IS NOT NULL)
        OR (NOT collision_coverage AND collision_deductible_usd IS NULL)
    ),
    CONSTRAINT policies_comprehensive_deductible_check CHECK (
        (comprehensive_coverage AND comprehensive_deductible_usd IS NOT NULL)
        OR (NOT comprehensive_coverage AND comprehensive_deductible_usd IS NULL)
    ),
    CONSTRAINT policies_deductibles_nonnegative_check CHECK (
        (collision_deductible_usd IS NULL OR collision_deductible_usd >= 0)
        AND (comprehensive_deductible_usd IS NULL OR comprehensive_deductible_usd >= 0)
    ),
    CONSTRAINT policies_coverage_type_check CHECK (coverage_type IN ('Full Coverage', 'Liability Only')),
    CONSTRAINT policies_full_coverage_check CHECK (
        coverage_type <> 'Full Coverage' OR (collision_coverage AND comprehensive_coverage)
    ),
    CONSTRAINT policies_liability_only_check CHECK (
        coverage_type <> 'Liability Only' OR (NOT collision_coverage AND NOT comprehensive_coverage)
    ),
    CONSTRAINT policies_liability_limit_check CHECK (liability_limit ~ '^[0-9]+/[0-9]+$'),
    CONSTRAINT policies_medpay_check CHECK (medpay_limit_usd >= 0),
    CONSTRAINT policies_status_check CHECK (policy_status IN ('Active', 'Expired', 'Cancelled')),
    CONSTRAINT policies_term_check CHECK (policy_end > policy_start)
);

CREATE TABLE claims (
    claim_id varchar NOT NULL PRIMARY KEY,
    policy_id varchar NOT NULL,
    vehicle_vin varchar(17) NOT NULL,
    vehicle_year integer NOT NULL,
    vehicle_make text NOT NULL,
    vehicle_model text NOT NULL,
    vehicle_acv_usd numeric(12,2) NOT NULL,
    incident_date date NOT NULL,
    incident_type varchar(60) NOT NULL,
    incident_description varchar(2000) NOT NULL,
    damage_description varchar(2000) NOT NULL,
    repair_estimate_usd numeric(12,2) NOT NULL,
    injuries_reported boolean NOT NULL,
    police_report_filed boolean NOT NULL,
    assigned_adjuster text NOT NULL,
    prior_claims_12mo integer NOT NULL,
    fraud_risk_score numeric(4,3) NOT NULL,
    claim_status text NOT NULL,
    created_at timestamptz NOT NULL,
    row_version bigint NOT NULL DEFAULT 1,
    CONSTRAINT claims_claim_id_check CHECK (claim_id ~ '^CLM-[0-9]{4}-[0-9]{4}$'),
    CONSTRAINT claims_policy_fk FOREIGN KEY (policy_id) REFERENCES policies(policy_id),
    CONSTRAINT claims_vehicle_fk FOREIGN KEY (vehicle_vin) REFERENCES vehicles(vin),
    CONSTRAINT claims_adjuster_fk FOREIGN KEY (assigned_adjuster) REFERENCES users(user_id),
    CONSTRAINT claims_policy_vehicle_fk FOREIGN KEY (policy_id, vehicle_vin)
        REFERENCES policies(policy_id, vin),
    CONSTRAINT claims_acv_check CHECK (vehicle_acv_usd >= 0),
    CONSTRAINT claims_repair_estimate_check CHECK (repair_estimate_usd >= 0),
    CONSTRAINT claims_prior_claims_check CHECK (prior_claims_12mo >= 0),
    CONSTRAINT claims_fraud_score_check CHECK (fraud_risk_score BETWEEN 0 AND 1),
    CONSTRAINT claims_status_check CHECK (
        claim_status IN ('Pending Review', 'Under Investigation', 'Escalated', 'Approved', 'Denied')
    ),
    CONSTRAINT claims_row_version_check CHECK (row_version >= 1)
);

CREATE TABLE documents (
    document_id varchar NOT NULL PRIMARY KEY,
    claim_id varchar NOT NULL,
    document_type text NOT NULL,
    description varchar(200) NOT NULL,
    upload_date date NOT NULL,
    page_count integer NOT NULL,
    ocr_status text NOT NULL,
    uploaded_by text NOT NULL,
    storage_key text,
    content_sha256 varchar(64),
    CONSTRAINT documents_document_id_check CHECK (document_id ~ '^DOC-[0-9]{5}$'),
    CONSTRAINT documents_claim_fk FOREIGN KEY (claim_id) REFERENCES claims(claim_id),
    CONSTRAINT documents_uploader_fk FOREIGN KEY (uploaded_by) REFERENCES users(user_id),
    CONSTRAINT documents_type_check CHECK (
        document_type IN (
            'FNOL_FORM', 'POLICE_REPORT', 'MEDICAL_REPORT', 'WITNESS_STATEMENT',
            'DAMAGE_PHOTOS', 'REPAIR_ESTIMATE', 'RENTAL_RECEIPT'
        )
    ),
    CONSTRAINT documents_page_count_check CHECK (page_count BETWEEN 1 AND 500),
    CONSTRAINT documents_ocr_status_check CHECK (ocr_status IN ('Completed', 'Pending', 'Failed')),
    CONSTRAINT documents_storage_key_check CHECK (storage_key IS NULL OR storage_key <> ''),
    CONSTRAINT documents_sha256_check CHECK (content_sha256 IS NULL OR content_sha256 ~ '^[0-9a-f]{64}$')
);

CREATE TABLE ingestion_runs (
    run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_name text NOT NULL,
    sha256 varchar(64) NOT NULL,
    policies_rows integer NOT NULL,
    claims_rows integer NOT NULL,
    documents_rows integer NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    CONSTRAINT ingestion_runs_sha256_check CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ingestion_runs_counts_check CHECK (
        policies_rows >= 0 AND claims_rows >= 0 AND documents_rows >= 0
    )
);
