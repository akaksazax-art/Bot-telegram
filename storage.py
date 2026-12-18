import asyncio
import hashlib
import zipfile
from pathlib import Path

CHUNK = 4 * 1024 * 1024  # 4MB


class Storage:
    def __init__(self, base_dir: Path, max_concurrent: int = 50):
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._sem = asyncio.Semaphore(max_concurrent)

    @staticmethod
    def generate_id(user_id: int, filename: str, salt: str) -> str:
        raw = f"{user_id}:{filename}:{salt}".encode()
        return hashlib.sha256(raw).hexdigest()[:16]

    async def save_stream(self, stream, dest: Path) -> tuple[str, int]:
        """يحفظ stream مع SHA-256. يرجع (hash, size)."""
        h = hashlib.sha256()
        total = 0
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")

        async with self._sem:
            with open(tmp, "wb") as f:
                async for chunk in stream:
                    f.write(chunk)
                    h.update(chunk)
                    total += len(chunk)
            tmp.rename(dest)
        return h.hexdigest(), total

    async def extract_zip(self, zip_path: Path, extract_dir: Path,
                          max_size: int = 5 * 1024**3) -> list[Path]:
        """فك zip بأمان (ضد zip bombs + path traversal)."""
        extract_dir.mkdir(parents=True, exist_ok=True)
        extracted: list[Path] = []
        total = 0

        def _do():
            nonlocal total
            with zipfile.ZipFile(zip_path) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    # حماية zip bomb
                    total += info.file_size
                    if total > max_size:
                        raise ValueError(
                            f"Zip bomb محتمل: {total} > {max_size}"
                        )
                    # حماية path traversal
                    name = info.filename
                    if ".." in name or name.startswith("/") or "\\" in name:
                        continue
                    target = extract_dir / name
                    # حماية إضافية
                    try:
                        target.resolve().relative_to(extract_dir.resolve())
                    except ValueError:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(target, "wb") as dst:
                        while True:
                            b = src.read(CHUNK)
                            if not b:
                                break
                            dst.write(b)
                    extracted.append(target)

        await asyncio.to_thread(_do)
        return extracted
