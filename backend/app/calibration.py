import os
import time
from pathlib import Path
from uuid import uuid4

import numpy as np
from fastapi import APIRouter, Depends, HTTPException


from backend.app import storage as db
from backend.app.core.schemas import (
    CalibrationComplete,
    CalibrationStart,
    Intent,
    SignalFrame,
)
from ml.spectral import train

router = APIRouter(prefix="/api/v1")
root = Path(os.getenv("NIVO_DATA_DIR", ".nivo-data"))
negatives = {
    "REST",
    "READING",
    "THINKING",
    "EYE_MOVEMENT",
    "BLINK",
    "MOVEMENT",
    "ARTIFACT",
}


class Trial(SignalFrame):
    label: str


def load(key, user):
    data = db.get(db.calibrations, key, user)
    if not data:
        raise HTTPException(404, "Calibration not found")
    return data


@router.post("/calibration/start")
def start(body: CalibrationStart, user=Depends(db.current)):
    key = uuid4().hex
    data = {
        "status": "recording",
        "device": body.device,
        "trials": body.trials,
        "labels": [],
    }
    with db.engine.begin() as conn:
        conn.execute(db.calibrations.insert().values(id=key, owner=user, data=data))
    return {
        "calibration_id": key,
        "instructions": "Record repeated one-second NIVO cues, rest and movement negatives, then optional intents.",
        "labels": sorted(negatives | {"NIVO"} | set(Intent._value2member_map_)),
    }


def update(key, old, new):
    t = db.calibrations
    with db.engine.begin() as conn:
        count = len(old["labels"])
        result = conn.execute(
            t.update()
            .where(t.c.id == key, t.c.revision == count)
            .values(data=new, revision=count + 1)
        )
        if result.rowcount != 1:
            raise HTTPException(409, "Calibration changed")


@router.post("/calibration/{key}/trials")
def record(key: str, body: Trial, user=Depends(db.current)):
    data = load(key, user)
    if data["status"] != "recording" or len(data["labels"]) >= data["trials"]:
        raise HTTPException(409, "Recording closed")
    if (
        body.label not in negatives | {"NIVO"} | set(Intent._value2member_map_)
        or body.sampling_rate != 250
        or len(body.samples) != 6
        or any(len(c) != 250 for c in body.samples)
        or not np.isfinite(body.samples).all()
    ):
        raise HTTPException(
            422, "Expected a supported label and finite 6 × 250 samples at 250 Hz"
        )
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = uuid4().hex + ".npy"
    np.save(folder / name, body.samples)
    new = {
        **data,
        "labels": data["labels"] + [body.label],
        "files": data.get("files", []) + [name],
    }
    try:
        update(key, data, new)
    except Exception:
        (folder / name).unlink(missing_ok=True)
        raise
    return {"recorded": len(new["labels"])}


@router.get("/models")
def models(user=Depends(db.current)):
    return [
        {k: v for k, v in m.items() if k != "centers"} for m in db.history(user)
    ] + [{"version": "baseline-1", "name": "baseline-spectral"}]


@router.post("/models/train")
@router.post("/calibration/complete")
def complete(body: CalibrationComplete, user=Depends(db.current)):
    key = body.calibration_id
    data = load(key, user)
    labels = data["labels"]
    if (
        len(labels) != data["trials"]
        or "NIVO" not in labels
        or not negatives.intersection(labels)
        or (body.labels and body.labels != labels)
    ):
        raise HTTPException(
            422,
            "Finish all trials including NIVO and negative examples with matching labels",
        )
    samples = [np.load(root / key / name) for name in data["files"]]
    model = train(samples, labels)
    version = uuid4().hex
    model.update(version=version, calibration_id=key, name="spectral-centroid")
    with db.engine.begin() as conn:
        db.ensure_row(
            conn, db.models, id=user, owner=user, data={"name": model["name"]}
        )
        conn.execute(
            db.versions.insert().values(
                id=version,
                owner=user,
                model_id=user,
                calibration_id=key,
                data=model,
                created=time.time(),
            )
        )
        conn.execute(
            db.calibrations.update()
            .where(db.calibrations.c.id == key)
            .values(data={**data, "status": "complete", "model_version": version})
        )
    return {
        "status": "complete",
        "model_version": version,
        "accuracy": model["accuracy"],
        "evaluated": model["evaluated"],
    }
