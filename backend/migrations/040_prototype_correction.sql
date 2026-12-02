-- Prototype corrections invalidate every unsigned optical judgment, because the
-- nearest-prototype ranking is computed across the whole inventory.  A single
-- catalogue generation keeps the invalidation global and cheap.
CREATE TABLE label_catalog_state (
    id smallint PRIMARY KEY CHECK (id=1),
    generation bigint NOT NULL CHECK (generation>=0),
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO label_catalog_state(id,generation) VALUES (1,0);

CREATE TABLE label_catalog_changes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    accession_code text NOT NULL REFERENCES disc_accessions(code),
    change_kind text NOT NULL CHECK (change_kind IN ('addition','correction')),
    previous_prototype_hex text,
    prototype_hex text NOT NULL CHECK (prototype_hex ~ '^[0-9a-f]{16}$'),
    previous_radial_landmarks jsonb,
    radial_landmarks jsonb NOT NULL CHECK (jsonb_array_length(radial_landmarks)=6),
    previous_inventory_digest text NOT NULL CHECK (previous_inventory_digest ~ '^[0-9a-f]{64}$'),
    inventory_digest text NOT NULL CHECK (inventory_digest ~ '^[0-9a-f]{64}$'),
    previous_generation bigint NOT NULL,
    generation bigint NOT NULL,
    note text,
    changed_by text NOT NULL REFERENCES users(username),
    changed_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((change_kind='correction') = (previous_prototype_hex IS NOT NULL))
);

-- Superseded judgments are copied here before the mutable prediction row is
-- replaced, so the reasoning behind an old decision remains auditable.
CREATE TABLE label_prediction_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    inspection_code text NOT NULL,
    nearest_accession text NOT NULL,
    orientation text NOT NULL CHECK (orientation IN ('face','mirrored')),
    score float NOT NULL,
    margin float NOT NULL,
    candidates jsonb NOT NULL,
    reference_digest text NOT NULL CHECK (length(reference_digest)=64),
    catalog_generation bigint NOT NULL,
    superseded_reason text NOT NULL CHECK (superseded_reason IN ('catalog_changed','recalculated')),
    superseded_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE label_predictions
    ADD COLUMN catalog_generation bigint NOT NULL DEFAULT 0,
    ADD COLUMN calculated_at timestamptz NOT NULL DEFAULT now();

-- A signed manifest freezes both the prototype generation and the exact
-- prediction that justified the release.
ALTER TABLE archive_manifests
    ADD COLUMN catalog_generation bigint NOT NULL DEFAULT 0,
    ADD COLUMN prediction_evidence jsonb;

-- Backfill the basis of manifests signed before this migration so their
-- historical reasoning stays visible exactly as it stood.
UPDATE archive_manifests AS manifest
SET prediction_evidence=jsonb_build_object(
    'inspection_code', prediction.inspection_code,
    'nearest_accession', prediction.nearest_accession,
    'orientation', prediction.orientation,
    'score', prediction.score,
    'margin', prediction.margin,
    'candidates', prediction.candidates,
    'reference_digest', prediction.reference_digest,
    'catalog_generation', prediction.catalog_generation,
    'calculated_at', to_char(prediction.calculated_at AT TIME ZONE 'UTC',
                             'YYYY-MM-DD"T"HH24:MI:SS.US+00:00'))
FROM immutable_readbacks AS readback, label_predictions AS prediction
WHERE manifest.readback_code=readback.code
  AND prediction.inspection_code=readback.inspection_code;
