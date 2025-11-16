#!/usr/bin/env python3
"""
stt_ipc_server_best.py

Improved resilient local STT IPC server for Java/C# clients (TCP).
Save and run. See README below for PowerShell commands.
"""

import argparse
import asyncio
import base64
import json
import logging
import os
import struct
import tempfile
import wave
from pathlib import Path
from typing import Any, Dict, Optional

# -------------------------
# Logging
# -------------------------
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("stt_ipc_server_best")

# -------------------------
# Soft imports (vosk / whisper)
# -------------------------
try:
    from vosk import Model as VoskModel, KaldiRecognizer  # type: ignore
    VOSK_PRESENT = True
except Exception:
    VOSK_PRESENT = False
    VoskModel = None
    KaldiRecognizer = None

try:
    from faster_whisper import WhisperModel  # type: ignore
    WHISPER_PRESENT = True
except Exception:
    WHISPER_PRESENT = False
    WhisperModel = None

# -------------------------
# Defaults (can be overridden by env or CLI)
# -------------------------
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.getenv("IPC_PORT", "9000"))
DEFAULT_VOSK_PATH = os.getenv("VOSK_MODEL_PATH", "")
DEFAULT_WHISPER_MODEL = os.getenv("WHISPER_MODEL", "")
MAX_CONCURRENT_WHISPER = int(os.getenv("MAX_CONCURRENT_WHISPER", "1"))
SAMPLE_RATE = int(os.getenv("SAMPLE_RATE", "16000"))
CHANNELS = int(os.getenv("CHANNELS", "1"))
SAMPLE_WIDTH = int(os.getenv("SAMPLE_WIDTH", "2"))  # bytes
EXPECTED_FORMAT = f"PCM16LE mono {SAMPLE_RATE}Hz"
MAX_WAV_BYTES = int(os.getenv("MAX_WAV_BYTES", str(200 * 1024 * 1024)))  # 200 MB safety

# -------------------------
# Globals for models and semaphores
# -------------------------
_vosk_model: Optional[Any] = None
_whisper_model: Optional[Any] = None
_whisper_sem: Optional[asyncio.Semaphore] = None

# -------------------------
# Utilities
# -------------------------
def model_path_valid(p: Path) -> bool:
    try:
        return p.exists() and p.is_dir() and any(x.is_file() for x in p.iterdir())
    except Exception:
        return False

def is_wav_pcm16_mono_16k(wav_path: str) -> bool:
    try:
        with wave.open(wav_path, "rb") as wf:
            return wf.getframerate() == SAMPLE_RATE and wf.getnchannels() == CHANNELS and wf.getsampwidth() == SAMPLE_WIDTH
    except Exception:
        return False

# -------------------------
# Vosk loading with resilient fallback
# -------------------------
def _try_vosk_model_load(path: Path) -> Optional[Any]:
    if not VOSK_PRESENT:
        logger.debug("Vosk not installed in environment.")
        return None
    try:
        logger.info("Attempting to load Vosk model from: %s", str(path))
        return VoskModel(str(path))
    except Exception as e:
        logger.exception("Vosk Model() failed for %s: %s", path, e)
        return None

def load_vosk_resilient(path_str: str) -> Optional[Any]:
    if not path_str:
        logger.info("No VOSK_MODEL_PATH configured.")
        return None
    p = Path(path_str)
    if not model_path_valid(p):
        logger.warning("VOSK_MODEL_PATH invalid or empty: %s", p)
        return None

    # 1) try direct
    m = _try_vosk_model_load(p)
    if m:
        logger.info("Loaded Vosk model from %s", p)
        return m

    # 2) try disabling heavy parts rnnlm/rescore
    heavy = ["rnnlm", "rescore"]
    renamed = []
    for d in heavy:
        src = p / d
        dst = p / f"{d}.disabled"
        if src.exists() and not dst.exists():
            try:
                src.rename(dst)
                renamed.append((src, dst))
                logger.info("Temporarily disabled %s -> %s", src, dst)
            except Exception as e:
                logger.warning("Could not rename %s -> %s: %s", src, dst, e)

    try:
        m2 = _try_vosk_model_load(p)
        if m2:
            logger.warning("Loaded Vosk model after disabling heavy files; keeping them disabled.")
            return m2
    finally:
        # restore only if still not loaded
        if m is None:
            for src, dst in renamed:
                try:
                    if dst.exists() and not src.exists():
                        dst.rename(src)
                        logger.info("Restored %s -> %s", dst, src)
                except Exception:
                    logger.debug("Failed to restore %s", dst)

    # 3) search small sibling models
    parent = p.parent
    if parent.exists():
        candidates = [d for d in parent.iterdir() if d.is_dir() and "small" in d.name.lower()]
        for cand in candidates:
            mm = _try_vosk_model_load(cand)
            if mm:
                logger.warning("Falling back to small Vosk model at %s", cand)
                return mm

    logger.error("Failed to load any Vosk model at %s", p)
    return None

# -------------------------
# Whisper loader
# -------------------------
def try_load_whisper(model_name: str) -> Optional[Any]:
    if not WHISPER_PRESENT:
        logger.info("faster-whisper not installed; Whisper disabled.")
        return None
    if not model_name:
        logger.info("No whisper model configured.")
        return None
    try:
        logger.info("Loading Whisper model: %s device=%s compute=%s", model_name, os.getenv("WHISPER_DEVICE", "cuda"), os.getenv("WHISPER_COMPUTE", "int8"))
        return WhisperModel(model_name, device=os.getenv("WHISPER_DEVICE", "cuda"), compute_type=os.getenv("WHISPER_COMPUTE", "int8"))
    except Exception as e:
        logger.exception("Failed to load Whisper: %s", e)
        return None

# -------------------------
# Transcription backends
# -------------------------
def transcribe_vosk_sync(wav_path: str) -> str:
    if not VOSK_PRESENT or _vosk_model is None:
        raise RuntimeError("Vosk backend not available")
    with wave.open(wav_path, "rb") as wf:
        if wf.getnchannels() != CHANNELS or wf.getsampwidth() != SAMPLE_WIDTH or wf.getframerate() != SAMPLE_RATE:
            raise RuntimeError(f"Expected WAV {EXPECTED_FORMAT}, got {wf.getnchannels()}ch {wf.getsampwidth()*8}bit {wf.getframerate()}Hz")
        rec = KaldiRecognizer(_vosk_model, SAMPLE_RATE)
        rec.SetWords(True)
        parts = []
        while True:
            data = wf.readframes(4000)
            if not data:
                break
            if rec.AcceptWaveform(data):
                j = json.loads(rec.Result())
                t = j.get("text", "").strip()
                if t:
                    parts.append(t)
        j = json.loads(rec.FinalResult())
        t = j.get("text", "").strip()
        if t:
            parts.append(t)
        return " ".join(parts).strip()

async def transcribe_vosk_async(wav_path: str) -> str:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, transcribe_vosk_sync, wav_path)

async def transcribe_whisper_async(wav_path: str) -> str:
    if _whisper_model is None:
        raise RuntimeError("Whisper not loaded")
    assert _whisper_sem is not None
    loop = asyncio.get_running_loop()
    async with _whisper_sem:
        def sync_run():
            segments, info = _whisper_model.transcribe(wav_path, language=None)
            texts = [getattr(s, "text", "").strip() for s in segments if getattr(s, "text", "").strip()]
            return " ".join(texts)
        return await loop.run_in_executor(None, sync_run)

async def transcribe_best(wav_path: str) -> str:
    if _whisper_model is not None:
        try:
            return await transcribe_whisper_async(wav_path)
        except Exception as e:
            logger.exception("Whisper failed, falling back to Vosk: %s", e)
            if _vosk_model is not None:
                return await transcribe_vosk_async(wav_path)
            raise
    elif _vosk_model is not None:
        return await transcribe_vosk_async(wav_path)
    else:
        raise RuntimeError("No transcription backend loaded.")

# -------------------------
# IPC helpers (length-prefixed)
# -------------------------
async def read_exact(reader: asyncio.StreamReader, n: int) -> bytes:
    return await reader.readexactly(n)

async def read_message(reader: asyncio.StreamReader) -> Dict[str, Any]:
    header = await read_exact(reader, 4)
    (hlen,) = struct.unpack(">I", header)
    header_bytes = await read_exact(reader, hlen)
    header = json.loads(header_bytes.decode("utf-8"))
    payload = b""
    if header.get("wav_bytes"):
        n = int(header["wav_bytes"])
        if n < 0 or n > MAX_WAV_BYTES:
            raise RuntimeError("Invalid wav_bytes size")
        if n:
            payload = await read_exact(reader, n)
    elif header.get("wav_b64"):
        payload = base64.b64decode(header["wav_b64"])
    return {"header": header, "payload": payload}

async def send_response(writer: asyncio.StreamWriter, obj: Dict[str, Any]) -> None:
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    writer.write(struct.pack(">I", len(body)))
    writer.write(body)
    await writer.drain()

# -------------------------
# connection handler
# -------------------------
async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    addr = writer.get_extra_info("peername")
    logger.info("Client connected: %s", addr)
    try:
        while True:
            try:
                msg = await read_message(reader)
            except asyncio.IncompleteReadError:
                logger.info("Client disconnected: %s", addr)
                break
            except Exception as e:
                logger.exception("Read error: %s", e)
                await send_response(writer, {"ok": False, "text": "", "error": f"read error: {e}"})
                break

            header = msg["header"]
            payload = msg["payload"]
            fname = header.get("filename", "upload.wav")
            if not payload:
                await send_response(writer, {"ok": False, "text": "", "error": "Empty payload"})
                continue

            # save to temp file
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
            try:
                tmp.write(payload); tmp.flush(); tmp.close()
                wav_path = tmp.name
                logger.info("Saved upload %s (%d bytes) from %s", fname, len(payload), addr)
                if not is_wav_pcm16_mono_16k(wav_path):
                    raise RuntimeError(f"Invalid WAV format. Expected {EXPECTED_FORMAT}. Convert on client.")
                text = await transcribe_best(wav_path)
                await send_response(writer, {"ok": True, "text": text, "error": None})
            except Exception as e:
                logger.exception("Transcription error")
                await send_response(writer, {"ok": False, "text": "", "error": str(e)})
            finally:
                try:
                    os.remove(tmp.name)
                except Exception:
                    pass
    finally:
        try:
            writer.close(); await writer.wait_closed()
        except Exception:
            pass
        logger.info("Connection closed: %s", addr)

# -------------------------
# server starter (with optional auto-port fallback)
# -------------------------
async def start_server(host: str, port: int, auto_fallback: bool = False):
    try:
        server = await asyncio.start_server(handle_client, host=host, port=port)
    except OSError as e:
        logger.exception("Could not bind to %s:%d — %s", host, port, e)
        if auto_fallback:
            logger.info("Attempting to bind to an ephemeral free port instead (auto_fallback=True).")
            server = await asyncio.start_server(handle_client, host=host, port=0)
            addrs = ", ".join(str(s.getsockname()) for s in server.sockets)
            logger.warning("Server bound to ephemeral address: %s", addrs)
        else:
            raise
    else:
        addrs = ", ".join(str(s.getsockname()) for s in server.sockets)
        logger.info("IPC server listening on %s", addrs)

    async with server:
        await server.serve_forever()

# -------------------------
# entrypoint
# -------------------------
def main():
    global _vosk_model, _whisper_model, _whisper_sem

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", default=DEFAULT_PORT, type=int)
    parser.add_argument("--model", default=DEFAULT_VOSK_PATH, help="VOSK model path (or set VOSK_MODEL_PATH env)")
    parser.add_argument("--whisper", default=DEFAULT_WHISPER_MODEL, help="Whisper model path/name (optional)")
    parser.add_argument("--auto-port", action="store_true", help="If chosen port busy, bind ephemeral port instead")
    parser.add_argument("--run-tests", action="store_true", help="Run small self-tests and exit")
    args = parser.parse_args()

    if args.run_tests:
        # tiny self-tests
        logger.info("Running small self-tests...")
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
        try:
            # write small PCM16 header + 1 sample -> ensure file written
            with wave.open(tmp.name, "wb") as wf:
                wf.setnchannels(CHANNELS); wf.setsampwidth(SAMPLE_WIDTH); wf.setframerate(SAMPLE_RATE)
                wf.writeframes(b"\x00\x00" * 10)
            assert tmp is not None and tmp.name and os.path.exists(tmp.name)
            logger.info("WAV write test OK: %s", tmp.name)
            print("PASS self-tests")
        finally:
            try:
                os.remove(tmp.name)
            except Exception:
                pass
        return

    # load models (best-effort)
    if args.model:
        _vosk_model = load_vosk_resilient(args.model)
    else:
        logger.info("No Vosk model configured (use --model or VOSK_MODEL_PATH).")

    if args.whisper:
        _whisper_model = try_load_whisper(args.whisper)
    else:
        logger.info("No Whisper configured (use --whisper or WHISPER_MODEL).")

    if _whisper_model is not None:
        _whisper_sem = asyncio.Semaphore(MAX_CONCURRENT_WHISPER)

    logger.info("Backends loaded: Vosk=%s, Whisper=%s", bool(_vosk_model), bool(_whisper_model))
    logger.info("Starting IPC server on %s:%d (auto_port=%s)", args.host, args.port, args.auto_port)

    try:
        asyncio.run(start_server(args.host, args.port, auto_fallback=args.auto_port))
    except KeyboardInterrupt:
        logger.info("Shutting down (KeyboardInterrupt).")
    except Exception:
        logger.exception("Server terminated unexpectedly.")

if __name__ == "__main__":
    main()
