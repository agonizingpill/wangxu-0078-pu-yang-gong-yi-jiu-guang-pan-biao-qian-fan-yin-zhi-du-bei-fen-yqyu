"""Record optical label evidence and its reproducible nearest prototype."""
from pydantic import BaseModel,Field
from psycopg.types.json import Jsonb

from core.errors import DomainError
from core.jobs import enqueue
from domain.catalog import Hash16,Radius,Ref,accession
from domain.label_metric import closest


class ImageInput(BaseModel):
    code:Ref
    label_hex:Hash16
    radii:list[Radius]=Field(min_length=6,max_length=6)
    optical_ref:Ref


class ReverseInput(BaseModel):
    physical_ring:Ref
    photo_ref:Ref
    reverse_checked:bool


def current_generation(conn):
    row=conn.execute("SELECT generation FROM label_catalog_state WHERE id=1").fetchone()
    if row is None:
        raise DomainError(409,"Label catalogue state is unavailable")
    return row["generation"]


def inspection(conn,code,*,lock=False):
    query="SELECT * FROM label_inspections WHERE code=%s"
    row=conn.execute(query+(" FOR UPDATE" if lock else ""),(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Label inspection not found")
    return row


def create(conn,code,form,actor):
    accession(conn,code)
    return conn.execute("INSERT INTO label_inspections VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                        (form.code,code,form.label_hex,Jsonb(form.radii),form.optical_ref,actor)).fetchone()


def reverse(conn,code,form,actor):
    image=inspection(conn,code,lock=True)
    expected=accession(conn,image["accession_code"])
    if not form.reverse_checked or expected["physical_ring"]!=form.physical_ring:
        raise DomainError(409,"Matching physical ring on the reverse side must be witnessed")
    return conn.execute("INSERT INTO reverse_side_witnesses VALUES (%s,%s,%s,%s) RETURNING *",
                        (code,form.physical_ring,form.photo_ref,actor)).fetchone()


def queue(conn,code):
    inspection(conn,code)
    return enqueue(conn,"orient_disc_label",{"code":code})


def stale(conn,prediction,generation=None):
    """A judgment is expired once the prototype catalogue has moved past it."""
    if generation is None:
        generation=current_generation(conn)
    return prediction["catalog_generation"]!=generation


def lock_catalog(conn):
    """Serialise every decision against the prototype catalogue-wide generation."""
    row=conn.execute("SELECT * FROM label_catalog_state WHERE id=1 FOR UPDATE").fetchone()
    if row is None:
        raise DomainError(409,"Label catalogue state is unavailable")
    return row["generation"]


def approved(conn,code,expected_code):
    """Confirm the original disc after recalculation, keeping only-read receipts reusable."""
    generation=lock_catalog(conn)
    found=prediction(conn,code,recalculated=True)
    if found["catalog_generation"]!=generation:
        raise DomainError(409,"Optical label diagnosis is expired and must be recalculated")
    if found["nearest_accession"]!=expected_code:
        raise DomainError(409,"Optical label identity does not support this accession")
    if found["score"]>.20 or found["margin"]<.055:
        raise DomainError(409,"Optical label identity does not support this accession")
    return found


def snapshot(row):
    """Freeze a judgment exactly as it stood when a manifest was signed."""
    return {"inspection_code":row["inspection_code"],"nearest_accession":row["nearest_accession"],
            "orientation":row["orientation"],"score":row["score"],"margin":row["margin"],
            "candidates":row["candidates"],"reference_digest":row["reference_digest"],
            "catalog_generation":row["catalog_generation"],
            "calculated_at":row["calculated_at"].isoformat() if hasattr(row["calculated_at"],"isoformat") else row["calculated_at"]}


def prediction(conn,code,*,required=True,recalculated=False):
    row=conn.execute("SELECT * FROM label_predictions WHERE inspection_code=%s",(code,)).fetchone()
    if row is None:
        if required:
            raise DomainError(409,"Optical label diagnosis is missing")
        return None
    # When the catalogue has changed every unsigned judgment is expired; the
    # caller must run the worker again before the row may be relied upon.
    if not recalculated and stale(conn,row):
        raise DomainError(409,"Optical label diagnosis is expired and must be recalculated")
    return row


def history(conn,code):
    rows=conn.execute("SELECT * FROM label_prediction_history WHERE inspection_code=%s ORDER BY id DESC",
                      (code,)).fetchall()
    return rows


def supersede(conn,row,reason):
    conn.execute("INSERT INTO label_prediction_history(inspection_code,nearest_accession,orientation,score,"
                 "margin,candidates,reference_digest,catalog_generation,superseded_reason) "
                 "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                 (row["inspection_code"],row["nearest_accession"],row["orientation"],row["score"],
                  row["margin"],Jsonb(row["candidates"]),row["reference_digest"],
                  row["catalog_generation"],reason))
    conn.execute("DELETE FROM label_predictions WHERE inspection_code=%s",(row["inspection_code"],))


def calculate(conn,code):
    # Take the catalogue-wide lock first so a correction cannot land between the
    # ranking query and the judgment we store.
    generation=lock_catalog(conn)
    image=inspection(conn,code,lock=True)
    prior=conn.execute("SELECT * FROM label_predictions WHERE inspection_code=%s",(code,)).fetchone()
    if prior:
        if prior["catalog_generation"]==generation:
            return prior
        supersede(conn,prior,"catalog_changed")
    candidates,digest_value=closest(conn,image)
    selected=candidates[0]
    return conn.execute("INSERT INTO label_predictions(inspection_code,nearest_accession,orientation,score,"
                        "margin,candidates,reference_digest,catalog_generation,calculated_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,now()) RETURNING *",
                        (code,selected["code"],selected["orientation"],selected["distance"],
                         candidates[1]["distance"]-selected["distance"],Jsonb(candidates),digest_value,
                         generation)).fetchone()
