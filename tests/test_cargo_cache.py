import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.cargo_cache import restore_source_times


class CargoCacheTests(unittest.TestCase):
    def test_only_restore_matching_sources_at_the_same_path(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "proxy/src/main.rs"
            dependency = root / ".cache/vendor/src/lib.rs"
            options = root / "proxy/options.json"
            output = root / ".cache/target/build/generated.rs"
            for path in (source, dependency, options, output):
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(b"old")
                os.utime(path, (100, 100.5))
            restore_source_times(root)

            renamed = source.with_name("new.rs")
            renamed.write_bytes(source.read_bytes())
            options.write_bytes(b"new")
            for path in (source, dependency, options, output, renamed):
                os.utime(path, (200, 200))
            restore_source_times(root)

            for path in (source, dependency):
                self.assertEqual(path.stat().st_mtime, 100)
            for path in (options, output, renamed):
                self.assertEqual(path.stat().st_mtime, 200)
            self.assertEqual(options.read_bytes(), b"new")
