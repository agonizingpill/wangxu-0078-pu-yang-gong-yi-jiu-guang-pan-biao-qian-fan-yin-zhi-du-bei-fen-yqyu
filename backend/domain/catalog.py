"""Record physical archive media and the independent approved content digest."""
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel,Field,StringConstraints
from psycopg.types.json import Jsonb
from core.errors import DomainError
from domain.label_metric import digest,inventory

Ref=Annotated[str,StringConstraints(strip_whitespace=True,pattern=r"^[A-Z0-9-]{3,35}$")]
Hash16=Annotated[str,StringConstraints(pattern=r"^[0-9a-f]{16}$")]
Hash64=Annotated[str,StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Radius=Annotated[float,Field(ge=0,le=1)]


class License(StrEnum):
    AUTHORISED="authorised"
    PUBLIC_DOMAIN="public_domain"
    RESTRICTED="restricted"


class AccessionInput(BaseModel):
    code:Ref
    title:str=Field(min_length=3,max_length=120)
    physical_ring:Ref
    license:License
    declared_digest:Hash64
    prototype_hex:Hash16
    radial_landmarks:list[Radius]=Field(min_length=6,max_length=6)


class PrototypeInput(BaseModel):
    """Supervisor-supplied replacement for a mis-transcribed label prototype."""
    prototype_hex:Hash16
    radial_landmarks:list[Radius]=Field(min_length=6,max_length=6)
    correction_note:str=Field(min_length=3,max_length=200)


def accession(conn,code,*,lock=False):
    query="SELECT * FROM disc_accessions WHERE code=%s"
    row=conn.execute(query+(" FOR UPDATE" if lock else ""),(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Archive disc accession not found")
    return row


def add(conn,form,actor):
    # Serialise with corrections so the recorded inventory digest describes the
    # catalogue exactly as it stood before this row appears.
    state=conn.execute("SELECT * FROM label_catalog_state WHERE id=1 FOR UPDATE").fetchone()
    before=digest(inventory(conn))
    row=conn.execute("INSERT INTO disc_accessions VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                     (form.code,form.title,form.physical_ring,form.license.value,form.declared_digest,
                      form.prototype_hex,Jsonb(form.radial_landmarks))).fetchone()
    after=digest(inventory(conn))
    if after!=before:
        generation=state["generation"]+1
        conn.execute("UPDATE label_catalog_state SET generation=%s,updated_at=now() WHERE id=1",(generation,))
        conn.execute("INSERT INTO label_catalog_changes(accession_code,change_kind,prototype_hex,"
                     "radial_landmarks,previous_inventory_digest,inventory_digest,previous_generation,"
                     "generation,changed_by) VALUES (%s,'addition',%s,%s,%s,%s,%s,%s,%s)",
                     (form.code,form.prototype_hex,Jsonb(form.radial_landmarks),before,after,
                      state["generation"],generation,actor))
    # The bumped generation alone expires every unsigned judgment: a new
    # prototype competes for every other disc's nearest match.
    return row


def correct_prototype(conn,code,form,actor):
    """Replace the prototype on behalf of the supervisor and expire all judgments.

    label_catalog_state is the catalogue-wide lock: correction, signing and any
    read-back verification that depends on a judgment all take it before reading
    the generation, so the version a sign-off settles against is the version
    visible when the sign-off commits.
    """
    state=conn.execute("SELECT * FROM label_catalog_state WHERE id=1 FOR UPDATE").fetchone()
    target=accession(conn,code,lock=True)
    if (form.prototype_hex==target["prototype_hex"]
            and all(abs(a-b)<=1e-12 for a,b in zip(form.radial_landmarks,target["radial_landmarks"],
                                                    strict=True))):
        raise DomainError(409,"Replacement prototype is identical to the recorded one")
    before=digest(inventory(conn))
    conn.execute("UPDATE disc_accessions SET prototype_hex=%s,radial_landmarks=%s WHERE code=%s",
                 (form.prototype_hex,Jsonb(form.radial_landmarks),code))
    after=digest(inventory(conn))
    generation=state["generation"]+1
    conn.execute("UPDATE label_catalog_state SET generation=%s,updated_at=now() WHERE id=1",(generation,))
    conn.execute("INSERT INTO label_catalog_changes(accession_code,change_kind,previous_prototype_hex,"
                 "prototype_hex,previous_radial_landmarks,radial_landmarks,previous_inventory_digest,"
                 "inventory_digest,previous_generation,generation,changed_by,note) "
                 "VALUES (%s,'correction',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                 (code,target["prototype_hex"],form.prototype_hex,Jsonb(target["radial_landmarks"]),
                  Jsonb(form.radial_landmarks),before,after,state["generation"],generation,actor,
                  form.correction_note))
    # Predictions are now stale for every inspection, not just the corrected
    # accession: the nearest neighbour may have been a third disc entirely.  The
    # generation bump makes them unusable; recalculation archives them.
    return {"code":code,"generation":generation,"catalog_digest":after,
            "prototype_hex":form.prototype_hex,"radial_landmarks":form.radial_landmarks,
            "corrected_by":actor,"note":form.correction_note}


def eligible(item):
    if item["license"]==License.RESTRICTED:
        raise DomainError(409,"This accession license prohibits archive backing")
