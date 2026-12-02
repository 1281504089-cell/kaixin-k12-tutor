"""Install the signed desktop math material seed as an account knowledge base."""

from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

from deeptutor.services.rag import page_recognition
from deeptutor.services.rag.source_pages import SourceRef, public_source, source_digest

NAME = "初中数学长期资料"
SEED = Path(__file__).with_name("math-material-defaults")
MANIFEST = ".kaixin-math-materials.json"
BOOKS = (
    "数学大通关核心母题57招.pdf",
    "孟帝数学中考手写笔记.pdf",
    "数学大通关初中必会112个考点(1).pdf",
)


def install(seed: Path | None = None) -> str:
    """Publish the library once, leaving existing libraries and removals alone."""
    if seed is None:
        from .remote_math_seed import seed_path

        seed = SEED if (SEED / MANIFEST).is_file() else seed_path()
    if not (seed / MANIFEST).is_file():
        return "not_included"
    from deeptutor.multi_user.knowledge_access import account_kb_manager
    from deeptutor.multi_user.paths import get_account_path_service
    from deeptutor.services.file_io import atomic_write_json

    paths = get_account_path_service()
    marker = paths.get_runtime_state_dir() / "bundled-math-materials-v1.json"
    if marker.exists():
        return "already_installed"
    manifest = json.loads((seed / MANIFEST).read_text(encoding="utf-8"))
    originals = manifest["originals"]
    if manifest["version"] != 1 or set(originals) != set(BOOKS):
        raise ValueError("Invalid math material inventory")
    manager = account_kb_manager()
    parent = manager.base_dir
    target = parent / NAME
    if target.is_symlink() or (target.exists() and not (target / MANIFEST).is_file()):
        return "name_in_use"
    if target.exists():
        # A prior launch may have finished the copy before registering it.
        if json.loads((target / MANIFEST).read_text(encoding="utf-8")) != manifest:
            return "name_in_use"
    else:
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".math-materials-", dir=parent) as temporary:
            stage = Path(temporary) / "library"
            (stage / "raw").mkdir(parents=True)
            payload = {f"raw/{key}": value["sha256"] for key, value in originals.items()}
            payload[page_recognition.DATABASE] = manifest["index_sha256"]
            for key, expected in payload.items():
                source = seed / key
                if key.startswith("raw/") and re.fullmatch(r"[a-f0-9]{64}", expected):
                    # Windows tar can extract portable archive names. Keep the original title in the library.
                    portable = seed / "raw" / f"{expected}.pdf"
                    if portable.is_file() or portable.is_symlink():
                        source = portable
                if source.is_symlink() or not source.resolve().is_relative_to(seed.resolve()):
                    raise ValueError("Linked math material file")
                destination = stage / key
                # APFS can give each account independent writable files without duplicating the signed books.
                cloned = sys.platform == "darwin" and subprocess.run(
                    ["/bin/cp", "-c", source, destination], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ).returncode == 0
                if not cloned:
                    shutil.copyfile(source, destination)
                if source_digest(destination) != expected:
                    raise ValueError(f"Math material verification failed: {key}")
            with closing(sqlite3.connect((stage / page_recognition.DATABASE).as_uri() + "?mode=ro", uri=True)) as db:
                rows = {
                    (key, digest): count for key, digest, count in db.execute(
                        "SELECT source_key,digest,COUNT(DISTINCT page) FROM pages GROUP BY source_key,digest"
                    )
                }
                if rows != {(key, row["sha256"]): row["indexed_pages"] for key, row in originals.items()}:
                    raise ValueError("Math material index does not match its originals")
            atomic_write_json(stage / MANIFEST, manifest)
            stage.rename(target)
    if NAME not in manager.list_knowledge_bases():
        manager.register_knowledge_base(
            NAME, "初中数学母题、考点与中考手写笔记，支持按原页查找。", bundled=True,
        )
    atomic_write_json(marker, {"version": 1})
    return "installed"


def install_for_current_account() -> str:
    """A desktop can also have authenticated students with separate local accounts."""
    try:
        return install()
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        return "invalid_or_unavailable"


def selected_book(title: str) -> str:
    def exact(value):
        return re.sub(r"\s+|[《》]", "", value).removesuffix(".pdf")

    name = exact(title)
    for key, short in zip(BOOKS, ("核心母题57招", "孟帝中考手写笔记", "初中必会112个考点"), strict=True):
        if name in {exact(key), exact(key).removesuffix("(1)"), short}:
            return key
    return ""


def _authorized_library(*, strict=False):
    from deeptutor.core.errors import AccessError
    from deeptutor.multi_user.knowledge_access import resolve_for_rag
    from deeptutor.multi_user.paths import get_account_path_service
    from deeptutor.services.workspace.knowledge import qualified_kb_id

    install_for_current_account()
    root = get_account_path_service().get_knowledge_bases_root() / NAME
    ref = qualified_kb_id(NAME)
    if not (root / MANIFEST).is_file():
        return None
    try:
        resource = resolve_for_rag(ref)
    except AccessError:
        if strict:
            raise
        return None
    if resource is not None and (resource.base_dir / resource.name).resolve() == root.resolve():
        return root, ref
    return None


def selected_version(key: str) -> str:
    library = _authorized_library()
    if library is None or key not in BOOKS:
        return ""
    root, _ = library
    entry = json.loads((root / MANIFEST).read_text(encoding="utf-8"))["originals"][key]
    if page_recognition.pdf_source(root, key).stat().st_size == entry["bytes"]:
        return entry["sha256"]
    return ""


def attachment_page(query: str, digest: str, deadline: float) -> int | None:
    """Reuse the saved OCR when the quoted PDF bytes were already fingerprinted."""
    if time.perf_counter() >= deadline:
        return None
    library = _authorized_library()
    if library is None:
        return None
    root, _ = library
    manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    if not any(row["sha256"] == digest for row in manifest["originals"].values()):
        return None
    return page_recognition.attachment_page(
        root, query, digest, deadline=deadline, verify_original=False,
    )


def references(query: str, deadline: float, *, exercise: bool, key: str = "", digest: str = ""):
    """Return a page locator only. The existing original reader validates it."""
    if time.perf_counter() >= deadline:
        return [], []
    library = _authorized_library(strict=bool(key))
    if library is None:
        if key:
            raise LookupError("Preferred math material is unavailable")
        return [], []
    root, ref = library
    matches = page_recognition._matching_pages(
        root, query, [key] if key else None, digest=digest, deadline=deadline,
        exercise_only=exercise, verify_original=False,
    )
    if not matches:
        return [], []
    _, key, digest, page = matches[0]
    source = public_source(SourceRef(
        kb_ref=ref, document_key=key, source_digest=digest, page_index=page - 1,
    ))
    source.update(type="rag", kb_name=ref, source=key, document_key=key,
                  source_digest=digest, page=page, page_index=page - 1,
                  page_status="needs_ocr", requires_original_read=True, bundled_math_material=True)
    return [json.dumps({"text": "", "requires_original_read": True})], [source]
