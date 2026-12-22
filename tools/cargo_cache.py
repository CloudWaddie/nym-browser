import hashlib
import json
import os


def restore_source_times(root):
    """Match tar's whole-second timestamps only for byte-identical Cargo inputs."""
    cache = root / ".cache"
    target = cache / "target"
    target.mkdir(exist_ok=True)
    manifest = target / "source-times.json"
    previous = json.loads(manifest.read_bytes()) if manifest.exists() else {}
    current = {}
    sources = [
        root / "proxy",
        *(
            p
            for p in cache.iterdir()
            if p != target and not p.is_symlink() and p.is_dir()
        ),
    ]
    for source in sources:
        for path in source.rglob("*"):
            if path.suffix not in {".rs", ".toml", ".json"} or not path.is_file():
                continue
            if path.is_symlink():
                continue
            name = path.relative_to(root).as_posix()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            info = path.stat()
            mtime = int(info.st_mtime)
            if name in previous and previous[name][0] == digest:
                mtime = previous[name][1]
                os.utime(path, (info.st_atime, mtime))
            current[name] = [digest, mtime]
    manifest.write_text(json.dumps(current), encoding="utf-8")
