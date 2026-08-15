#!/usr/bin/env python3
"""Generate four-view product references and batch replace e-commerce templates."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import mimetypes
import os
import shutil
import sys
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # Checked only when rendering, so --help always works.
    Image = None


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
PRINT_LOCK = threading.Lock()


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Template:
    source_group: str
    source_path: Path
    relative_path: Path
    sha256: str

    @property
    def template_id(self) -> str:
        return f"{self.source_group}/{self.relative_path.as_posix()}"


def say(message: str) -> None:
    with PRINT_LOCK:
        print(message, flush=True)


def require_pillow() -> None:
    if Image is None:
        raise SystemExit("Pillow is required. Install it with: python -m pip install pillow")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_image(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS


def safe_name(name: str) -> str:
    return "".join(char if char.isalnum() or char in "-_ ." else "_" for char in name).strip() or "templates"


def extract_archive(archive: Path, work_dir: Path) -> Path:
    target = work_dir / "extracted" / safe_name(archive.stem)
    if target.exists():
        return target
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            destination = (target / member.filename).resolve()
            if not destination.is_relative_to(target.resolve()):
                raise RuntimeError(f"Unsafe ZIP member: {member.filename}")
        source.extractall(target)
    return target


def collect_roots(values: list[str], work_dir: Path) -> list[tuple[str, Path, bool]]:
    roots: list[tuple[str, Path, bool]] = []
    seen: set[Path] = set()
    for raw in values:
        candidate = Path(raw).expanduser().resolve()
        if not candidate.exists():
            raise FileNotFoundError(f"Template source does not exist: {candidate}")
        if candidate.is_file() and candidate.suffix.lower() == ".zip":
            roots.append((safe_name(candidate.stem), extract_archive(candidate, work_dir), False))
            continue
        if candidate.is_file():
            roots.append((safe_name(candidate.stem), candidate, True))
            continue
        roots.append((safe_name(candidate.name), candidate, False))
        for archive in candidate.rglob("*.zip"):
            resolved = archive.resolve()
            if resolved not in seen:
                roots.append((safe_name(archive.stem), extract_archive(archive, work_dir), False))
                seen.add(resolved)
    return roots


def discover_templates(values: list[str], work_dir: Path) -> list[Template]:
    templates: list[Template] = []
    seen_paths: set[Path] = set()
    for group, root, single_file in collect_roots(values, work_dir):
        files = [root] if single_file else sorted(path for path in root.rglob("*") if is_image(path))
        for source_path in files:
            resolved = source_path.resolve()
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            relative = Path(source_path.name) if single_file else source_path.relative_to(root)
            templates.append(Template(group, source_path, relative, sha256(source_path)))
    if not templates:
        raise RuntimeError("No JPG, JPEG, PNG, or WEBP template images were found.")
    return sorted(templates, key=lambda item: item.template_id)


def endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base if base.endswith("/images/edits") else f"{base}/images/edits"


def key_from_args(args: argparse.Namespace) -> str:
    key = os.environ.get(args.api_key_env, "")
    if key:
        return key
    if getattr(args, "interactive", False):
        import getpass

        key = getpass.getpass(f"API key for {args.api_key_env}: ").strip()
    if not key:
        raise SystemExit(f"Set {args.api_key_env} or use --interactive. Do not write API keys into files.")
    return key


def build_multipart(fields: list[tuple[str, str]], files: list[tuple[str, Path]]) -> tuple[str, bytes]:
    boundary = f"----ProductImage{uuid.uuid4().hex}"
    body = bytearray()
    for name, value in fields:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")
    for name, path in files:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'.encode())
        body.extend(f"Content-Type: {mime}\r\n\r\n".encode())
        body.extend(path.read_bytes())
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return boundary, bytes(body)


def provider_edit(
    base_url: str,
    api_key: str,
    prompt: str,
    input_images: list[Path],
    model: str,
    size: str,
    timeout: int,
    workshop_save: bool,
) -> bytes:
    fields = [("prompt", prompt), ("model", model), ("n", "1"), ("size", size)]
    boundary, body = build_multipart(fields, [("image", image) for image in input_images])
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent": "Codex product-image-replace/1.0",
    }
    if workshop_save:
        headers["X-Workshop-Save"] = "true"
    request = Request(endpoint(base_url), data=body, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:800]
        raise ProviderError(f"Provider HTTP {error.code}: {detail}", error.code) from error
    except URLError as error:
        raise ProviderError(f"Provider network error: {error.reason}") from error
    except TimeoutError as error:
        raise ProviderError("Provider request timed out") from error
    try:
        item = payload["data"][0]
    except (KeyError, IndexError, TypeError) as error:
        raise ProviderError(f"Unexpected provider response: {json.dumps(payload)[:800]}") from error
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        try:
            with urlopen(Request(item["url"], headers={"User-Agent": headers["User-Agent"]}), timeout=timeout) as response:
                return response.read()
        except (HTTPError, URLError) as error:
            raise ProviderError(f"Could not download generated image: {error}") from error
    raise ProviderError("Provider returned neither data[0].url nor data[0].b64_json")


def with_retries(job: str, attempts: int, task: Any) -> bytes:
    error: ProviderError | None = None
    for attempt in range(1, attempts + 1):
        try:
            return task()
        except ProviderError as caught:
            error = caught
            retryable = caught.status is None or caught.status in {408, 409, 429} or caught.status >= 500
            if not retryable or attempt == attempts:
                break
            delay = min(30, 3 * attempt)
            say(f"RETRY {job}: attempt {attempt}/{attempts}, waiting {delay}s ({caught})")
            time.sleep(delay)
    assert error is not None
    raise error


def jpeg_bytes(content: bytes) -> tuple[bytes, tuple[int, int]]:
    require_pillow()
    with Image.open(io.BytesIO(content)) as source:
        source.load()
        width, height = source.size
        canvas = source.convert("RGB")
        output = io.BytesIO()
        canvas.save(output, "JPEG", quality=95, optimize=True)
        return output.getvalue(), (width, height)


def build_contact_sheet(images: list[Path], output: Path) -> None:
    require_pillow()
    if not images:
        return
    tile, label, columns = 240, 34, 5
    rows = (len(images) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * tile, rows * (tile + label)), "white")
    draw = ImageDraw.Draw(sheet)
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
    font = ImageFont.truetype(str(font_path), 14) if font_path.is_file() else ImageFont.load_default()
    for index, path in enumerate(images):
        with Image.open(path) as image:
            thumbnail = image.convert("RGB")
            thumbnail.thumbnail((tile, tile))
            x = (index % columns) * tile + (tile - thumbnail.width) // 2
            y = (index // columns) * (tile + label) + (tile - thumbnail.height) // 2
            sheet.paste(thumbnail, (x, y))
        caption = f"{path.parent.name}/{path.stem}"[:35]
        if not font_path.is_file():
            caption = caption.encode("ascii", errors="replace").decode("ascii")
        draw.text(((index % columns) * tile + 4, (index // columns) * (tile + label) + tile + 6), caption, fill="black", font=font)
    sheet.save(output, "JPEG", quality=92, optimize=True)


def write_prompt_plan(templates: list[Template], output: Path) -> None:
    default = (
        "Use the first input image only as the composition, scene, lighting, camera angle, and generic layout reference. "
        "Use the second input image as the exact identity reference for our product. Replace every product or product fragment "
        "with the exact product from the second image. Preserve our product's materials, colors, proportions, structure, and "
        "physically plausible scale and perspective. Remove all source-brand material: logos, brand names, slogans, watermarks, "
        "mascots, badges, product print, distinctive packaging, and promotional icons. Do not recreate them. Preserve only generic "
        "background context and unbranded visual hierarchy that remains accurate. If a branded or claim-heavy text region exists, "
        "turn it into a clean blank panel in the same layout rather than generating text. No new text, logo, watermark, mascot, "
        "badge, packaging, extra products, deformed objects, or changed product colors. High-quality photorealistic e-commerce image."
    )
    overrides = {template.template_id: "" for template in templates}
    payload = {"default": default, "overrides": overrides, "notes": "Fill only templates that need a more specific prompt. Empty overrides use default."}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def prompt_for(template: Template, prompt_map: dict[str, Any]) -> str:
    overrides = prompt_map.get("overrides", {})
    value = overrides.get(template.template_id) or overrides.get(f"sha256:{template.sha256}") or overrides.get(template.sha256)
    return value.strip() if isinstance(value, str) and value.strip() else prompt_map["default"].strip()


def cmd_four_view(args: argparse.Namespace) -> int:
    require_pillow()
    inputs = [Path(path).expanduser().resolve() for path in args.images]
    missing = [str(path) for path in inputs if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing product images: " + ", ".join(missing))
    output = Path(args.output).expanduser().resolve()
    prompt = Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else (
        "Using all input images as identity references for the same product, create one photorealistic e-commerce four-view "
        "catalog image. Pure seamless white background. Show four equal isolated views in a clean 2x2 layout with no divider lines: "
        "front, left three-quarter, right three-quarter, and side/top profile. Preserve the exact material, colors, dimensions, "
        "structure, and surface details of the supplied product. Remove hands, environments, labels, logos, packaging, text, "
        "watermarks, and unrelated objects. Keep all four product instances identical and fully visible with consistent scale."
    )
    api_key = key_from_args(args)
    content = with_retries("four-view", args.attempts, lambda: provider_edit(args.base_url, api_key, prompt, inputs, args.model, args.size, args.timeout, args.workshop_save))
    rendered, dimensions = jpeg_bytes(content)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(rendered)
    say(json.dumps({"output": str(output), "dimensions": f"{dimensions[0]}x{dimensions[1]}"}, ensure_ascii=False))
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    require_pillow()
    output = Path(args.output).expanduser().resolve()
    templates = discover_templates(args.templates, output / "_work")
    prompt_path = Path(args.prompts).expanduser().resolve()
    write_prompt_plan(templates, prompt_path)
    listing = output / "template-index.json"
    contact_sheet = output / "template-contact-sheet.jpg"
    listing.parent.mkdir(parents=True, exist_ok=True)
    listing.write_text(json.dumps([asdict(item) | {"source_path": str(item.source_path), "relative_path": item.relative_path.as_posix(), "template_id": item.template_id} for item in templates], ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    build_contact_sheet([item.source_path for item in templates], contact_sheet)
    say(json.dumps({"templates": len(templates), "unique": len({item.sha256 for item in templates}), "prompts": str(prompt_path), "index": str(listing), "contact_sheet": str(contact_sheet)}, ensure_ascii=False))
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    require_pillow()
    output = Path(args.output).expanduser().resolve()
    work = output / "_work"
    templates = discover_templates(args.templates, work)
    reference = Path(args.product_reference).expanduser().resolve()
    if not reference.is_file():
        raise FileNotFoundError(f"Missing product reference: {reference}")
    prompt_map = json.loads(Path(args.prompts).expanduser().read_text(encoding="utf-8"))
    if not isinstance(prompt_map.get("default"), str) or not prompt_map["default"].strip():
        raise RuntimeError("prompts.json requires a non-empty default prompt")
    grouped: dict[str, list[Template]] = {}
    for template in templates:
        grouped.setdefault(template.sha256, []).append(template)
    if args.dry_run:
        say(json.dumps({"templates": len(templates), "unique": len(grouped), "workers": args.workers, "output": str(output)}, ensure_ascii=False))
        return 0
    api_key = key_from_args(args)
    staging = output / "_staging"
    delivery = output / "deliverables"
    staging.mkdir(parents=True, exist_ok=True)
    delivery.mkdir(parents=True, exist_ok=True)
    successes: dict[str, tuple[bytes, tuple[int, int]]] = {}
    failures: dict[str, str] = {}

    def run_group(group_hash: str, members: list[Template]) -> tuple[str, bytes, tuple[int, int]]:
        leader = members[0]
        prompt = prompt_for(leader, prompt_map)
        content = with_retries(leader.template_id, args.attempts, lambda: provider_edit(args.base_url, api_key, prompt, [leader.source_path, reference], args.model, args.size, args.timeout, args.workshop_save))
        rendered, dimensions = jpeg_bytes(content)
        return group_hash, rendered, dimensions

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run_group, group_hash, members): group_hash for group_hash, members in grouped.items()}
        for future in as_completed(futures):
            group_hash = futures[future]
            try:
                returned_hash, rendered, dimensions = future.result()
                successes[returned_hash] = (rendered, dimensions)
                say(f"DONE {len(successes)}/{len(grouped)} {grouped[returned_hash][0].template_id}")
            except Exception as error:  # Keep remaining work running and report every failure.
                failures[group_hash] = str(error)
                say(f"FAILED {grouped[group_hash][0].template_id}: {error}")
    records: list[dict[str, Any]] = []
    delivered_images: list[Path] = []
    for group_hash, members in grouped.items():
        if group_hash not in successes:
            for template in members:
                records.append({"template_id": template.template_id, "sha256": group_hash, "status": "failed", "error": failures[group_hash]})
            continue
        rendered, dimensions = successes[group_hash]
        staged = staging / f"{group_hash}.jpg"
        staged.write_bytes(rendered)
        for template in members:
            destination = delivery / template.source_group / template.relative_path.with_suffix(".jpg")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(staged, destination)
            delivered_images.append(destination)
            records.append({"template_id": template.template_id, "sha256": group_hash, "status": "done", "output": str(destination), "dimensions": f"{dimensions[0]}x{dimensions[1]}"})
    manifest = output / "manifest.json"
    manifest.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    if delivered_images:
        build_contact_sheet(delivered_images, output / "delivery-contact-sheet.jpg")
        archive = output / "product-image-delivery.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for image in delivered_images:
                bundle.write(image, image.relative_to(delivery))
    if not args.keep_work:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(staging, ignore_errors=True)
    summary = {"templates": len(templates), "unique": len(grouped), "delivered": len(delivered_images), "failed": len(failures), "output": str(output), "manifest": str(manifest)}
    say(json.dumps(summary, ensure_ascii=False))
    return 1 if failures else 0


def api_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base-url", default=os.environ.get("PRODUCT_IMAGE_BASE_URL"), help="Provider root URL, e.g. https://host/v1")
    parser.add_argument("--api-key-env", default="PRODUCT_IMAGE_API_KEY", help="Environment variable containing the API key")
    parser.add_argument("--interactive", action="store_true", help="Prompt for the key without persisting it")
    parser.add_argument("--model", default="gpt-image-2")
    parser.add_argument("--size", default="auto")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--workshop-save", action="store_true")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    four = commands.add_parser("four-view", help="Generate a clean four-view white-background product reference")
    four.add_argument("--images", nargs="+", required=True)
    four.add_argument("--output", required=True)
    four.add_argument("--prompt-file")
    api_options(four)
    four.set_defaults(handler=cmd_four_view)
    plan = commands.add_parser("plan", help="Unpack templates, index them, and create a prompt-map skeleton")
    plan.add_argument("--templates", nargs="+", required=True)
    plan.add_argument("--output", required=True)
    plan.add_argument("--prompts", required=True)
    plan.set_defaults(handler=cmd_plan)
    batch = commands.add_parser("batch", help="Run hash-deduplicated parallel image replacement and package delivery")
    batch.add_argument("--templates", nargs="+", required=True)
    batch.add_argument("--product-reference", required=True)
    batch.add_argument("--prompts", required=True)
    batch.add_argument("--output", required=True)
    batch.add_argument("--workers", type=int, default=4)
    batch.add_argument("--dry-run", action="store_true")
    batch.add_argument("--keep-work", action="store_true")
    api_options(batch)
    batch.set_defaults(handler=cmd_batch)
    args = parser.parse_args()
    if hasattr(args, "base_url") and not args.base_url:
        parser.error("--base-url or PRODUCT_IMAGE_BASE_URL is required")
    if getattr(args, "workers", 1) < 1:
        parser.error("--workers must be at least 1")
    return args.handler(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit("Interrupted")
    except Exception as error:
        raise SystemExit(f"ERROR: {error}")
