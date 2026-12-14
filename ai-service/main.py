import io
import json
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

os.environ.setdefault("FLAGS_use_mkldnn", "0")
os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "False")

import numpy as np
import pdfplumber
import pypdfium2 as pdfium
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from PIL import Image, UnidentifiedImageError
from paddleocr import PaddleOCR
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.extraction.ocr_bridge import extract_from_ocr_result
from app.extraction.pipeline import extract_document
from app.schemas.extraction import ExtractFromBlocksRequest, ExtractionResponse

DPI = int(os.getenv("OCR_DPI", "200"))
MIN_TEXT_CHARS = int(os.getenv("MIN_TEXT_CHARS", "40"))
DET_LIMIT_SIDE = int(os.getenv("OCR_DET_LIMIT_SIDE", "960"))
MAX_UPLOAD_BYTES = 25 << 20
SCALE = DPI / 72.0
JOB_TTL_SECONDS = 7 * 24 * 60 * 60
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
DEFAULT_UPLOAD_DIR = Path(__file__).resolve().parents[1] / "BACKEND" / "uploads"
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(DEFAULT_UPLOAD_DIR)))

state = {}
ocr_lock = threading.Lock()


@asynccontextmanager
async def lifespan(app):
    redis_client = Redis.from_url(REDIS_URL, decode_responses=True)
    try:
        await redis_client.ping()
        app.state.redis = redis_client
        app.state.ocr = initialize_ocr()
        yield
    finally:
        await redis_client.aclose()


def initialize_ocr():
    if "ocr" not in state:
        state["ocr"] = PaddleOCR(
            lang="en",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            text_det_limit_side_len=DET_LIMIT_SIDE,
            text_det_limit_type="max",
        )
    return state["ocr"]


def emit_progress_event(event_callback, event, component, job_id, document_id, **details):
    logging.info(
        "event=%s component=%s job_id=%s document_id=%s details=%s",
        event,
        component,
        job_id,
        document_id,
        details,
    )
    if event_callback is not None:
        event_callback(
            event,
            component=component,
            job_id=job_id,
            document_id=document_id,
            **details,
        )


def process_document(
    file_path,
    force_ocr=False,
    job_id="-",
    document_id="-",
    component="ocr-service",
    event_callback=None,
):
    initialize_ocr()
    started_at = time.perf_counter()
    path = Path(file_path)
    emit_progress_event(
        event_callback,
        "DOCUMENT_LOADING",
        component,
        job_id,
        document_id,
    )
    try:
        data = path.read_bytes()
        emit_progress_event(
            event_callback,
            "OCR_STARTED",
            component,
            job_id,
            document_id,
            bytes=len(data),
        )
        result = process(
            data,
            force_ocr,
            job_id,
            document_id,
            component,
            event_callback,
        )
    except Exception as exc:
        emit_progress_event(
            event_callback,
            "OCR_FAILED",
            component,
            job_id,
            document_id,
            error_type=type(exc).__name__,
        )
        raise
    emit_progress_event(
        event_callback,
        "OCR_COMPLETED",
        component,
        job_id,
        document_id,
        pages=len(result["pages"]),
        seconds=round(time.perf_counter() - started_at, 3),
    )
    return result


app = FastAPI(title="OCR service", lifespan=lifespan)


def text_layer_lines(page):
    lines = []
    for line in page.extract_text_lines():
        x0 = line["x0"] * SCALE
        x1 = line["x1"] * SCALE
        top = line["top"] * SCALE
        bottom = line["bottom"] * SCALE
        lines.append(
            {
                "text": line["text"],
                "box": [[x0, top], [x1, top], [x1, bottom], [x0, bottom]],
                "confidence": 1.0,
            }
        )
    return lines


def run_ocr(
    image: Image.Image,
    page_number: int,
    job_id: str,
    document_id: str,
    component: str,
    event_callback=None,
):
    image_array = np.asarray(image.convert("RGB"))[:, :, ::-1]
    emit_progress_event(
        event_callback,
        "OCR_PAGE_STARTED",
        component,
        job_id,
        document_id,
        page=page_number,
    )
    with ocr_lock:
        results = state["ocr"].predict_iter(image_array)
        result = next(iter(results), None)
    if result is None:
        raise RuntimeError("PaddleOCR returned no result for page " + str(page_number))
    lines = [
        {
            "text": text,
            "box": np.asarray(box).tolist(),
            "confidence": round(float(score), 4),
        }
        for text, score, box in zip(
            result["rec_texts"], result["rec_scores"], result["rec_polys"]
        )
    ]
    emit_progress_event(
        event_callback,
        "OCR_PAGE_COMPLETED",
        component,
        job_id,
        document_id,
        page=page_number,
        lines=len(lines),
    )
    return {
        "page": page_number,
        "source": "ocr",
        "width": image.width,
        "height": image.height,
        "lines": lines,
    }


def process(
    data: bytes,
    force_ocr: bool = False,
    job_id: str = "-",
    document_id: str = "-",
    component: str = "ocr-service",
    event_callback=None,
):
    started_at = time.perf_counter()
    pages = []
    if data[:4] == b"%PDF":
        rendered = pdfium.PdfDocument(data)
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                for index, page in enumerate(pdf.pages):
                    lines = [] if force_ocr else text_layer_lines(page)
                    if sum(len(line["text"]) for line in lines) >= MIN_TEXT_CHARS:
                        pages.append(
                            {
                                "page": index + 1,
                                "source": "text_layer",
                                "width": round(page.width * SCALE),
                                "height": round(page.height * SCALE),
                                "lines": lines,
                            }
                        )
                        emit_progress_event(
                            event_callback,
                            "PAGE_TEXT_EXTRACTED",
                            component,
                            job_id,
                            document_id,
                            page=index + 1,
                            lines=len(lines),
                        )
                    else:
                        image = rendered[index].render(scale=SCALE).to_pil()
                        try:
                            pages.append(
                                run_ocr(
                                    image,
                                    index + 1,
                                    job_id,
                                    document_id,
                                    component,
                                    event_callback,
                                )
                            )
                        finally:
                            image.close()
        finally:
            rendered.close()
    else:
        try:
            with Image.open(io.BytesIO(data)) as image:
                pages.append(
                    run_ocr(
                        image,
                        1,
                        job_id,
                        document_id,
                        component,
                        event_callback,
                    )
                )
        except (UnidentifiedImageError, OSError) as exc:
            raise ValueError("Unsupported file: expected a PDF or an image") from exc
    return {"pages": pages, "seconds": round(time.perf_counter() - started_at, 3)}


async def read_upload(file: UploadFile):
    try:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the 25 MiB limit")
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    return data


@app.get("/health")
def health():
    return {"status": "ok", "dpi": DPI, "det_limit_side": DET_LIMIT_SIDE}


@app.post("/ocr")
async def ocr_sync(file: UploadFile = File(...), force_ocr: bool = False):
    data = await read_upload(file)
    try:
        return await run_in_threadpool(process, data, force_ocr)
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc


@app.post("/jobs", status_code=202)
async def create_job(request: Request, file: UploadFile = File(...), force_ocr: bool = False):
    data = await read_upload(file)
    job_id = uuid.uuid4().hex
    job_dir = UPLOAD_DIR / "ocr-jobs"
    job_path = job_dir / (job_id + ".upload")
    try:
        await run_in_threadpool(job_dir.mkdir, parents=True, exist_ok=True)
        await run_in_threadpool(job_path.write_bytes, data)
    except OSError as exc:
        logging.exception("could not store OCR job upload")
        raise HTTPException(status_code=500, detail="Could not store uploaded file") from exc

    job = {
        "job_id": job_id,
        "document_id": "",
        "file_path": str(job_path),
        "force_ocr": force_ocr,
        "remove_file_on_completion": True,
    }
    status_key = "ocr:job:" + job_id
    redis_client = request.app.state.redis
    pipeline = redis_client.pipeline(transaction=True)
    pipeline.hset(
        status_key,
        mapping={
            "job_id": job_id,
            "document_id": "",
            "status": "queued",
            "attempts": 0,
        },
    )
    pipeline.expire(status_key, JOB_TTL_SECONDS)
    pipeline.xadd("ocr:jobs", {"payload": json.dumps(job)})
    try:
        await pipeline.execute()
    except RedisError as exc:
        try:
            await run_in_threadpool(job_path.unlink, missing_ok=True)
        except OSError:
            logging.exception("could not remove upload after Redis enqueue failure")
        logging.exception("could not enqueue OCR job")
        raise HTTPException(status_code=503, detail="OCR queue is unavailable") from exc
    return {"job_id": job_id}


@app.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request):
    status = await request.app.state.redis.hgetall("ocr:job:" + job_id)
    if not status:
        raise HTTPException(status_code=404, detail="Unknown job")
    response: dict[str, Any] = {
        "job_id": status["job_id"],
        "document_id": status.get("document_id", ""),
        "status": status["status"],
        "attempts": int(status.get("attempts", "0")),
    }
    if "result" in status:
        response["result"] = json.loads(status["result"])
    if "error" in status:
        response["error"] = status["error"]
    return response


@app.post("/extract", response_model=ExtractionResponse)
async def extract_upload(file: UploadFile = File(...), force_ocr: bool = False):
    data = await read_upload(file)
    try:
        ocr_result = await run_in_threadpool(process, data, force_ocr)
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    return extract_from_ocr_result(ocr_result)


@app.post("/extract/from-ocr", response_model=ExtractionResponse)
def extract_from_ocr(payload: dict[str, Any] = Body(...)):
    return extract_from_ocr_result(payload)


@app.post("/extract/from-blocks", response_model=ExtractionResponse)
def extract_from_blocks(payload: ExtractFromBlocksRequest):
    return extract_document(payload.blocks)
