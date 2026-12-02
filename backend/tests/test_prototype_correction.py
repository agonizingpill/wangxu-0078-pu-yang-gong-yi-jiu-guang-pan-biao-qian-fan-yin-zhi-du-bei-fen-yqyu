"""Integration checks for prototype correction, expiration and signing order.

Run against a disposable PostgreSQL with the application environment set:
    python -m pytest tests -q
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from core.bootstrap import migrate
from core.db import transaction
from scripts.seed_demo import demo

USERS={
    "admin":("admin","admin-wangxu-demo"),
    "operator":("operator","operator-wangxu-demo"),
    "viewer":("viewer","viewer-wangxu-demo"),
}
PROTOTYPED={"DISC-TIDE":"84f0330fa55a1c72","DISC-DOCK":"33cc5a8100ff6e99","DISC-CLOSED":"f10ca3b465f2de07"}
RADII={"DISC-TIDE":[.12,.42,.75,.88,.56,.17],"DISC-DOCK":[.68,.25,.38,.20,.61,.74],
       "DISC-CLOSED":[.53,.81,.31,.63,.45,.22]}


@pytest.fixture(scope="module")
def client():
    migrate()
    demo()
    from main import app
    with TestClient(app) as test_client:
        yield test_client


def token(client,role):
    response=client.post("/auth/login",json={"username":USERS[role][0],"password":USERS[role][1]})
    assert response.status_code==200,response.text
    return {"Authorization":f"Bearer {response.json()['access_token']}"}


def reset_catalog():
    with transaction() as conn:
        conn.execute("DELETE FROM label_predictions")
        conn.execute("DELETE FROM label_prediction_history")
        conn.execute("DELETE FROM archive_manifests")
        conn.execute("DELETE FROM immutable_readbacks")
        conn.execute("DELETE FROM reverse_side_witnesses")
        conn.execute("DELETE FROM label_inspections")
        conn.execute("UPDATE label_catalog_state SET generation=0")
        conn.execute("DELETE FROM label_catalog_changes")
        for code,proto in PROTOTYPED.items():
            conn.execute("UPDATE disc_accessions SET prototype_hex=%s,radial_landmarks=%s WHERE code=%s",
                         (proto,json.dumps(RADII[code]),code))


def correct(client,code,hex_value,radii,note="标签样板录错，按实物更正"):
    return client.put(f"/accessions/{code}/prototype",headers=token(client,"admin"),
                      json={"prototype_hex":hex_value,"radial_landmarks":radii,"correction_note":note})


def seed_inspection(client,inspection,code,label,radii,optical):
    created=client.post(f"/accessions/{code}/labels",headers=token(client,"operator"),
                        json={"code":inspection,"label_hex":label,"radii":radii,"optical_ref":optical})
    assert created.status_code==201,created.text


def run_job(client,inspection):
    queued=client.post(f"/labels/{inspection}/predict",headers=token(client,"operator"))
    assert queued.status_code==202,queued.text
    job=queued.json()["job"]["id"]
    # The test drives the durable worker inline rather than relying on a container.
    from core.queue_worker import perform_one
    while perform_one():
        pass
    detail=client.get(f"/jobs/{job}",headers=token(client,"viewer"))
    assert detail.json()["status"]=="succeeded",detail.text


def full_evidence(client,code,label,radii,optical,inspection,ring,photo,receipt):
    """Label + judgment + reverse witness + exact read-back, all before correction."""
    seed_inspection(client,inspection,code,label,radii,optical)
    run_job(client,inspection)
    witness=client.post(f"/labels/{inspection}/reverse-proof",headers=token(client,"operator"),
                        json={"physical_ring":ring,"photo_ref":photo,"reverse_checked":True})
    assert witness.status_code==201,witness.text
    declared=client.get(f"/accessions/{code}",headers=token(client,"viewer")).json()["declared_digest"]
    recorded=client.post(f"/labels/{inspection}/readbacks",headers=token(client,"operator"),
                         json={"code":f"RB-{code}","observed_sha":declared,"device_receipt":receipt,
                               "write_blocked":True})
    assert recorded.status_code==201,recorded.text
    return declared


def sign(client,code,manifest):
    return client.post(f"/accessions/{code}/manifests",headers=token(client,"admin"),
                       json={"code":manifest,"readback_code":f"RB-{code}"})


def test_correction_expires_every_unsigned_judgment_and_blocks_readback(client):
    reset_catalog()
    full_evidence(client,"DISC-DOCK",PROTOTYPED["DISC-DOCK"],RADII["DISC-DOCK"],
                  "OPT-DOCK","LAB-DOCK","RING-DOCK","PHOTO-DOCK","RCPT-DOCK")
    full_evidence(client,"DISC-TIDE",PROTOTYPED["DISC-TIDE"],RADII["DISC-TIDE"],
                  "OPT-TIDE","LAB-TIDE","RING-TIDE","PHOTO-TIDE","RCPT-TIDE")

    # The supervisor replaces a mis-transcribed prototype (one bit off is enough).
    corrected=correct(client,"DISC-TIDE","84f0330fa55a1c73",RADII["DISC-TIDE"])
    assert corrected.status_code==200,corrected.text
    assert corrected.json()["generation"]==1

    # Every old judgment is expired, including those on other accessions.
    for inspection in ("LAB-DOCK","LAB-TIDE"):
        learned=client.get(f"/labels/{inspection}/predict",headers=token(client,"viewer"))
        assert learned.status_code==409,learned.text
        assert "expired" in learned.json()["detail"]
    with transaction() as conn:
        generations={row["catalog_generation"]
                     for row in conn.execute("SELECT catalog_generation FROM label_predictions").fetchall()}
        assert generations=={0}

    # The already-recorded read-back cannot be signed while recalculation is
    # pending, even though its digest still matches.
    blocked=sign(client,"DISC-DOCK","M-DOCK-PENDING")
    assert blocked.status_code==409,blocked.text
    assert "expired" in blocked.json()["detail"]


def test_recalculated_judgment_restores_signing_and_freezes_evidence(client):
    reset_catalog()
    full_evidence(client,"DISC-TIDE",PROTOTYPED["DISC-TIDE"],RADII["DISC-TIDE"],
                  "OPT-TIDE","LAB-TIDE","RING-TIDE","PHOTO-TIDE","RCPT-TIDE")
    correct(client,"DISC-TIDE","84f0330fa55a1c73",RADII["DISC-TIDE"])
    run_job(client,"LAB-TIDE")
    learned=client.get("/labels/LAB-TIDE/predict",headers=token(client,"viewer"))
    assert learned.status_code==200,learned.text
    assert learned.json()["catalog_generation"]==1
    assert learned.json()["nearest_accession"]=="DISC-TIDE"
    first=sign(client,"DISC-TIDE","M-TIDE-FIRST")
    assert first.status_code==201,first.text
    assert first.json()["catalog_generation"]==1
    assert first.json()["prediction_evidence"]["catalog_generation"]==1

    # The signed snapshot survives a later correction untouched.
    correct(client,"DISC-TIDE","fedcba9876543210",[.10,.38,.70,.85,.50,.20],"再次更正样板")
    stored=client.get("/manifests/M-TIDE-FIRST",headers=token(client,"viewer")).json()
    assert stored["prediction_evidence"]==first.json()["prediction_evidence"]
    assert stored["manifest_sha"]==first.json()["manifest_sha"]


def test_mirrored_reverse_print_survives_recalculation(client):
    reset_catalog()
    from domain.label_metric import mirror_hash
    mirrored=mirror_hash(PROTOTYPED["DISC-TIDE"])
    reversed_radii=RADII["DISC-TIDE"][::-1]
    full_evidence(client,"DISC-TIDE",mirrored,reversed_radii,"OPT-MIRROR",
                  "LAB-MIRROR","RING-TIDE","PHOTO-MIRROR","RCPT-MIRROR")
    before=client.get("/labels/LAB-MIRROR/predict",headers=token(client,"viewer")).json()
    assert before["orientation"]=="mirrored"
    correct(client,"DISC-TIDE","84f0330fa55a1c73",RADII["DISC-TIDE"])
    run_job(client,"LAB-MIRROR")
    after=client.get("/labels/LAB-MIRROR/predict",headers=token(client,"viewer")).json()
    # Recalculation still distinguishes a reverse-print label from a plain one
    # and still recognises the original disc, so the receipt remains usable.
    assert after["orientation"]=="mirrored",after
    assert after["nearest_accession"]=="DISC-TIDE",after
    signed=sign(client,"DISC-TIDE","M-MIRROR")
    assert signed.status_code==201,signed.text
    assert signed.json()["prediction_evidence"]["orientation"]=="mirrored"


def test_same_color_other_disc_is_rejected_after_correction(client):
    reset_catalog()
    # A mis-transcribed prototype made a DISC-DOCK label look like DISC-TIDE.
    # A same-color DISC-DOCK label: a few low bits differ from the other disc's
    # printed pattern, so a mis-entered TIDE prototype can capture it.
    sample=f"{int(PROTOTYPED['DISC-DOCK'],16)^0x3f:016x}"
    correct(client,"DISC-TIDE",sample,RADII["DISC-DOCK"],"样板误录为同色另一盘")
    full_evidence(client,"DISC-TIDE",sample,RADII["DISC-DOCK"],"OPT-WRONG",
                  "LAB-WRONG","RING-TIDE","PHOTO-WRONG","RCPT-WRONG")
    # The supervisor fixes the prototype back to the actual DISC-TIDE shape.
    correct(client,"DISC-TIDE",PROTOTYPED["DISC-TIDE"],RADII["DISC-TIDE"],"按实物更正样板")
    run_job(client,"LAB-WRONG")
    after=client.get("/labels/LAB-WRONG/predict",headers=token(client,"viewer")).json()
    assert after["nearest_accession"]=="DISC-DOCK",after
    refused=sign(client,"DISC-TIDE","M-WRONG")
    assert refused.status_code==409,refused.text
    assert "identity" in refused.json()["detail"]


def test_signing_uses_the_generation_visible_when_it_commits(client,monkeypatch):
    """A correction racing signing: the correction wins visible state, sign re-judges."""
    reset_catalog()
    full_evidence(client,"DISC-TIDE",PROTOTYPED["DISC-TIDE"],RADII["DISC-TIDE"],
                  "OPT-RACE","LAB-RACE","RING-TIDE","PHOTO-RACE","RCPT-RACE")
    from domain import catalog,manifests

    original=manifests.approved
    def correction_commits_between(conn,inspection_code,expected_code):
        # The correction lands before this sign-off settles; it must re-judge.
        catalog.correct_prototype(conn,expected_code,catalog.PrototypeInput(
            prototype_hex="84f0330fa55a1c73",radial_landmarks=RADII["DISC-TIDE"],
            correction_note="并发更正"),"admin")
        return original(conn,inspection_code,expected_code)
    monkeypatch.setattr(manifests,"approved",correction_commits_between)
    result=sign(client,"DISC-TIDE","M-RACE")
    assert result.status_code==409,result.text
    assert "expired" in result.json()["detail"]


def test_catalog_changes_keep_before_and_after_digests(client):
    reset_catalog()
    correct(client,"DISC-TIDE","84f0330fa55a1c73",RADII["DISC-TIDE"])
    with transaction() as conn:
        changes=conn.execute("SELECT * FROM label_catalog_changes ORDER BY id").fetchall()
    assert changes
    for change in changes:
        assert change["previous_inventory_digest"]!=change["inventory_digest"]
        assert change["generation"]==change["previous_generation"]+1
        assert change["changed_by"]=="admin"
