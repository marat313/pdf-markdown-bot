"""Whitelist numeric counters only, even when textPayload contains user data."""
import json
import re
import sys

keys = set("""bytes seconds cpu_seconds max_process_kib workers ocr issues ocr_calls
ocr_reuse tesseract_s raster_s extract_s prep rescued slowest_ocr_s slowest_page""".split())
for row in json.load(sys.stdin):
    msg = row.get("textPayload", "")
    match = re.match(r"^PDF timing stage=(pages|queue|storage_download|resources|conversion_and_send|client_before_final_part) ", msg)
    if match:
        fields = [s for s in msg.split() if s.split("=")[0] in keys and
                  re.fullmatch(r"[a-z_]+=[0-9]{1,14}(?:[.][0-9]{1,9})?", s)]
        print(row.get("timestamp"), match[1], *fields)
    elif re.fullmatch(r"PDF outcome (ok|partial|invalid|cancel|error)", msg):
        print(row.get("timestamp"), msg)
    elif row.get("severity") in ("ERROR", "CRITICAL") or msg.startswith("PDF error"):
        print(row.get("timestamp"), "worker failure",
              next((code for code in ("BrokenProcessPool", "MemoryError", "TimeoutError",
                    "PermissionDenied", "RuntimeError") if code in msg), "other"))
