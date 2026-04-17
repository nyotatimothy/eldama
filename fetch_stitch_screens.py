import json
import os
import re
import urllib.request
from pathlib import Path

API_KEY = os.getenv("STITCH_API_KEY") or os.getenv("GOOGLE_API_KEY")
if not API_KEY:
    raise RuntimeError("Missing STITCH_API_KEY (or GOOGLE_API_KEY) environment variable")
MCP_URL = "https://stitch.googleapis.com/mcp"
PROJECT_ID = "13186963464371092835"

SCREENS = [
    ("Design System", "asset-stub-assets-60389377754e43d6ac732066772fdf87-1775840857214"),
    ("Projects List", "193718aac73c46c5995c2f82e400cdc8"),
    ("Project Detail", "b733f4aa98b64dfab340e09ac2e9e5c9"),
    ("Dashboard", "40002756fef14ebc9fbc7f71d718f94d"),
    ("Engineers Directory", "65b66ae65553425ea965a64289c7aac1"),
    ("Daily Updates", "5a81078d6ec8493caa3ed17b582e2bac"),
    ("Compliance Tracker", "b9b2cbce65b241519db65549cdaadd84"),
    ("Knowledge Base", "b466aa34840c476a996972e32e291421"),
    ("Email Tracker", "bbc8ff8775c04afeabe523ffc390e992"),
    ("AI Assistant Chat", "9f3dfe041b894a91ae90cd3dd5158b31"),
    ("Design System", "asset-stub-assets-3589a10b27b541c0abd59138cde85821-1775842399065"),
    ("Design System", "asset-stub-assets-5c6f7f34c21a474bacf048113e15a333-1775842401004"),
    ("Design System", "asset-stub-assets-af848e6827a8494eaae145934ff00734-1775842405607"),
    ("Dashboard - Cyber Slate (Dark)", "6d97c7a5972a49a4abfddf6b3de90f5e"),
    ("Dashboard - Emerald Pure (Light)", "637a2b668f5f4a328cfc93ec490cd0ce"),
]


def mcp_tool_call(name, args, req_id):
    payload = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {
            "name": name,
            "arguments": args,
        },
    }
    req = urllib.request.Request(
        MCP_URL,
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": API_KEY,
        },
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        obj = json.loads(r.read().decode())

    if "error" in obj:
        raise RuntimeError(obj["error"])

    result = obj.get("result", {})
    content = result.get("content", [])
    if content and isinstance(content, list) and isinstance(content[0], dict) and "text" in content[0]:
        txt = content[0]["text"]
        try:
            return json.loads(txt)
        except Exception:
            return {"raw_text": txt}
    return result


def walk_downloads(obj, path="root"):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}"
            if k == "downloadUrl" and isinstance(v, str) and v.startswith("http"):
                out.append((path, v))
            else:
                out.extend(walk_downloads(v, p))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(walk_downloads(v, f"{path}[{i}]"))
    return out


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:90] or "item"


def infer_ext(url, ctype=""):
    u = url.lower()
    for ext in ("png", "jpg", "jpeg", "webp", "svg", "html", "pdf"):
        if f".{ext}" in u:
            return "jpg" if ext == "jpeg" else ext

    ct = (ctype or "").lower()
    if "png" in ct:
        return "png"
    if "jpeg" in ct:
        return "jpg"
    if "webp" in ct:
        return "webp"
    if "svg" in ct:
        return "svg"
    if "html" in ct:
        return "html"
    if "pdf" in ct:
        return "pdf"
    return "bin"


def main():
    ui = Path("ui")
    ui.mkdir(parents=True, exist_ok=True)

    manifest = []

    try:
        listed = mcp_tool_call("list_screens", {"projectId": PROJECT_ID}, "list-screens")
        (ui / "stitch_list_screens.json").write_text(json.dumps(listed, indent=2), encoding="utf-8")
    except Exception as e:
        (ui / "stitch_list_screens.error.txt").write_text(str(e), encoding="utf-8")

    for i, (title, sid) in enumerate(SCREENS, start=1):
        rec = {"index": i, "title": title, "screen_id": sid}
        try:
            data = mcp_tool_call(
                "get_screen",
                {
                    "name": f"projects/{PROJECT_ID}/screens/{sid}",
                    "projectId": PROJECT_ID,
                    "screenId": sid,
                },
                f"get-screen-{i}",
            )
            rec["ok"] = True
            rec["resource_name"] = data.get("name")

            json_path = ui / f"{i:02d}_{slug(title)}_{slug(sid)}.json"
            json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            rec["json_file"] = str(json_path)

            dls = walk_downloads(data)
            rec["download_count"] = len(dls)
            rec["download_urls"] = [u for _, u in dls]

            saved = []
            for j, (src, url) in enumerate(dls, start=1):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
                    with urllib.request.urlopen(req, timeout=180) as r:
                        blob = r.read()
                        ctype = r.headers.get("Content-Type", "")
                    ext = infer_ext(url, ctype)
                    out = ui / f"{i:02d}_{slug(title)}_{j:02d}_{slug(src.split('.')[-1])}.{ext}"
                    out.write_bytes(blob)
                    saved.append(str(out))
                except Exception as e:
                    saved.append(f"ERROR downloading {url}: {e}")

            rec["saved_files"] = saved

        except Exception as e:
            rec["ok"] = False
            rec["error"] = str(e)

        manifest.append(rec)

    manifest_path = ui / "stitch_fetch_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    ok = sum(1 for r in manifest if r.get("ok"))
    err = len(manifest) - ok
    saved = sum(1 for r in manifest for f in r.get("saved_files", []) if not str(f).startswith("ERROR"))

    print("screens_ok", ok)
    print("screens_error", err)
    print("files_saved", saved)
    print("manifest", str(manifest_path))


if __name__ == "__main__":
    main()
