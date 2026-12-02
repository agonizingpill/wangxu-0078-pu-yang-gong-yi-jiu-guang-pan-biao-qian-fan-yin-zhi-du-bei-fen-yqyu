"""Expose media accessions, label analysis and physical reverse verification."""
from fastapi import APIRouter,Depends
from core.access import allow
from core.db import transaction
from domain import catalog,inspections

router=APIRouter(tags=["Synthetic optical labels"])


@router.post("/accessions",status_code=201)
def add(form:catalog.AccessionInput,actor=Depends(allow("admin"))):
    with transaction() as conn:
        return catalog.add(conn,form,actor["username"])


@router.get("/accessions/{code}")
def register(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return catalog.accession(conn,code)


@router.put("/accessions/{code}/prototype")
def correct(code:str,form:catalog.PrototypeInput,actor=Depends(allow("admin"))):
    """The supervisor alone may replace a mis-transcribed prototype."""
    with transaction() as conn:
        return catalog.correct_prototype(conn,code,form,actor["username"])


@router.post("/accessions/{code}/prototype",status_code=201)
def correct_post(code:str,form:catalog.PrototypeInput,actor=Depends(allow("admin"))):
    """Same replacement, exposed for clients that only make POST corrections."""
    with transaction() as conn:
        return catalog.correct_prototype(conn,code,form,actor["username"])


@router.get("/accessions/{code}/catalog-changes")
def changes(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return conn.execute("SELECT * FROM label_catalog_changes WHERE accession_code=%s ORDER BY id",
                            (code,)).fetchall()


@router.post("/accessions/{code}/labels",status_code=201)
def take(code:str,form:inspections.ImageInput,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return inspections.create(conn,code,form,actor["username"])


@router.post("/labels/{code}/predict",status_code=202)
def infer(code:str,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return {"job":inspections.queue(conn,code)}


@router.get("/labels/{code}/predict")
def learn(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return inspections.prediction(conn,code)


@router.get("/labels/{code}/prediction-history")
def superseded(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return inspections.history(conn,code)


@router.post("/labels/{code}/reverse-proof",status_code=201)
def confirm(code:str,form:inspections.ReverseInput,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return inspections.reverse(conn,code,form,actor["username"])
