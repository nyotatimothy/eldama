from pathlib import Path
import re

SRC = Path("assets/design.html")
OUT_DIR = Path("ui/attached-designs")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80] or "design"


def find_title(prefix: str) -> str:
    comments = re.findall(r"<!--\s*([^>\n]+?)\s*-->", prefix)
    if comments:
        return comments[-1]
    return "Design"


def main() -> None:
    text = SRC.read_text(encoding="utf-8")
    marker = "<!DOCTYPE html>"

    starts = []
    idx = text.find(marker)
    while idx != -1:
        starts.append(idx)
        idx = text.find(marker, idx + 1)

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    manifest = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        doc = text[start:end].strip() + "\n"

        prefix = text[max(0, start - 300):start]
        title = find_title(prefix)

        file_name = f"{i + 1:02d}_{slug(title)}.html"
        out_path = OUT_DIR / file_name
        out_path.write_text(doc, encoding="utf-8")

        manifest.append({
            "index": i + 1,
            "title": title,
            "file": str(out_path),
        })

    manifest_path = OUT_DIR / "manifest.json"
    manifest_path.write_text(__import__("json").dumps(manifest, indent=2), encoding="utf-8")

    print(f"Extracted {len(manifest)} designs")
    print(f"Output directory: {OUT_DIR}")
    print(f"Manifest: {manifest_path}")


if __name__ == "__main__":
    main()
