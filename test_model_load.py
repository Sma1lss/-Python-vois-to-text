import sys, traceback, os
from pathlib import Path

print("python executable:", sys.executable)
p = os.environ.get("VOSK_MODEL_PATH")
print("VOSK_MODEL_PATH:", p)
if not p:
    print("VOSK_MODEL_PATH not set; exiting")
    sys.exit(1)

p = Path(p)
print("exists:", p.exists(), "is_dir:", p.is_dir())
if p.exists():
    print("Top entries:", sorted([str(x.name) for x in p.iterdir()])[:20])

try:
    from vosk import Model
    print("vosk import OK, attempting Model(...)")
    Model(str(p))
    print("Model() succeeded.")
except Exception:
    print("Model() failed with traceback:")
    traceback.print_exc()
