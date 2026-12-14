"""Post-update gate. Never print environment contents."""
import sys
import json

job = json.load(sys.stdin)
container = job["spec"]["template"]["spec"]["template"]["spec"]["containers"][0]
env = {e["name"]: e for e in container.get("env", [])}
if (container["image"] != sys.argv[1] or
        not any(c["type"] == "Ready" and str(c["status"]).lower() == "true"
                for c in job["status"]["conditions"]) or
        env.get("PDFSCAN_WORKERS", {}).get("value") != "4" or
        not {"BOT_TOKEN", "OWNER_ID", "PDFSCAN_BUCKET"}.issubset(env)):
    sys.exit("Job configuration or readiness check failed")
print("Image, readiness and required variable names verified")
