CREATE SEQUENCE fit_version_seq;

CREATE TABLE fit_versions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE,
    hull text NOT NULL REFERENCES model_hulls(code),
    status text NOT NULL CHECK (status IN ('active', 'candidate', 'retired')),
    calibration_rows integer NOT NULL CHECK (calibration_rows > 0),
    calibration_sha256 text NOT NULL,
    fore_gain_per_fore_kg numeric(12,6) NOT NULL,
    fore_gain_per_aft_kg numeric(12,6) NOT NULL,
    aft_gain_per_fore_kg numeric(12,6) NOT NULL,
    aft_gain_per_aft_kg numeric(12,6) NOT NULL,
    combined_residual_mm numeric(12,5) NOT NULL,
    note text,
    created_by text REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    activated_at timestamptz,
    retired_at timestamptz
);
CREATE INDEX fit_versions_hull ON fit_versions(hull, id DESC);
CREATE UNIQUE INDEX fit_versions_one_active ON fit_versions(hull) WHERE status = 'active';

CREATE TABLE fit_version_samples (
    fit_version_id bigint NOT NULL REFERENCES fit_versions(id) ON DELETE CASCADE,
    reference text NOT NULL REFERENCES calibration_pairs(reference),
    PRIMARY KEY (fit_version_id, reference)
);

CREATE TABLE acceptance_readings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reference text NOT NULL UNIQUE,
    hull text NOT NULL REFERENCES model_hulls(code),
    batch text NOT NULL,
    fore_g integer NOT NULL CHECK (fore_g BETWEEN 0 AND 3000),
    aft_g integer NOT NULL CHECK (aft_g BETWEEN 0 AND 3000),
    fore_gain_mm numeric(6,3) NOT NULL CHECK (fore_gain_mm >= 0),
    aft_gain_mm numeric(6,3) NOT NULL CHECK (aft_gain_mm >= 0),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    recorded_by text NOT NULL REFERENCES users(username),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    corrected_by text REFERENCES users(username),
    corrected_at timestamptz,
    CHECK (fore_g > 0 OR aft_g > 0)
);
CREATE INDEX acceptance_readings_batch ON acceptance_readings(hull, batch);

CREATE TABLE fit_comparisons (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    hull text NOT NULL REFERENCES model_hulls(code),
    baseline_version text NOT NULL REFERENCES fit_versions(code),
    candidate_version text NOT NULL REFERENCES fit_versions(code),
    acceptance_batch text NOT NULL,
    acceptance_rows integer NOT NULL CHECK (acceptance_rows > 0),
    readings_digest text NOT NULL,
    baseline_fore_max_mm numeric(12,6) NOT NULL,
    baseline_aft_max_mm numeric(12,6) NOT NULL,
    candidate_fore_max_mm numeric(12,6) NOT NULL,
    candidate_aft_max_mm numeric(12,6) NOT NULL,
    fore_not_worse boolean NOT NULL,
    aft_not_worse boolean NOT NULL,
    one_end_improved boolean NOT NULL,
    passed boolean NOT NULL,
    detail jsonb NOT NULL,
    supersedes bigint REFERENCES fit_comparisons(id),
    superseded_by bigint REFERENCES fit_comparisons(id),
    voided_reason text,
    note text,
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX fit_comparisons_hull ON fit_comparisons(hull, id DESC);

ALTER TABLE jobs ADD COLUMN fit_version text REFERENCES fit_versions(code);
