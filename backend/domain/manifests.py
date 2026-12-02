"""Release one independent archive receipt bound to the exact read-back digest."""
from hashlib import sha256
import json

from pydantic import BaseModel
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.catalog import Ref,accession,eligible
from domain.inspections import approved,inspection,lock_catalog,snapshot
from domain.readbacks import readback


class ReleaseInput(BaseModel):
    code:Ref
    readback_code:Ref


def get(conn,code):
    row=conn.execute("SELECT * FROM archive_manifests WHERE code=%s",(code,)).fetchone()
    if not row:
        raise DomainError(404,"No released archive manifest")
    return row


def release(conn,code,form,actor):
    # Signing locks the catalogue generation first: whichever correction commits
    # after this point cannot retroactively change what the manifest asserts.
    generation=lock_catalog(conn)
    physical=accession(conn,code,lock=True)
    eligible(physical)
    proof=readback(conn,form.readback_code)
    considered=inspection(conn,proof["inspection_code"])
    if considered["accession_code"]!=code or proof["observed_sha"]!=physical["declared_digest"]:
        raise DomainError(409,"Read-back is not from this accession and exact content")
    witness=conn.execute("SELECT * FROM reverse_side_witnesses WHERE inspection_code=%s",
                         (proof["inspection_code"],)).fetchone()
    if witness is None:
        raise DomainError(409,"Physical reverse-side evidence is required")
    # A late-arriving older receipt is only admissible if the current catalogue
    # still recognises the same disc; a stale judgment can never be waved through.
    judgment=approved(conn,proof["inspection_code"],code)
    if judgment["catalog_generation"]!=generation:
        raise DomainError(409,"Optical label diagnosis is expired and must be recalculated")
    if actor in {proof["recorded_by"],witness["witnessed_by"],considered["collected_by"]}:
        raise DomainError(409,"Manifest reviewer must be independent of physical evidence")
    frozen=snapshot(judgment)
    data={"accession":code,"physical_ring":physical["physical_ring"],"side_photo":witness["photo_ref"],
          "observed_sha":proof["observed_sha"],"read_only_receipt":proof["device_receipt"],
          "orientation":judgment["orientation"],"catalog_generation":generation,
          "prediction":frozen}
    digest=sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return conn.execute("INSERT INTO archive_manifests(code,accession_code,readback_code,manifest_sha,evidence,"
                        "released_by,catalog_generation,prediction_evidence) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (form.code,code,form.readback_code,digest,Jsonb(data),actor,generation,
                         Jsonb(frozen))).fetchone()
