async def save_stream(self, stream, dest: Path) -> tuple[str, int]:
    """يحفظ stream (BytesIO أو async stream) مع SHA-256. يرجع (hash, size)."""
    h = hashlib.sha256()
    total = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")

    async with self._sem:
        with open(tmp, "wb") as f:
            if hasattr(stream, "__aiter__"):
                async for chunk in stream:
                    f.write(chunk)
                    h.update(chunk)
                    total += len(chunk)
            else:
                while True:
                    chunk = stream.read(CHUNK)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    total += len(chunk)
        tmp.rename(dest)
    return h.hexdigest(), total
