"""Exercise the UnityPy writer shipped in the worker."""
import random
import unittest
from unittest.mock import patch

from UnityPy.enums import CompressionFlags
from UnityPy.helpers import CompressionHelper


class BundleCompression(unittest.TestCase):
    def test_mixed_chunks_choose_storage_independently(self):
        for version in (8, 9):
            for codec in (CompressionFlags.LZ4, CompressionFlags.LZ4HC):
                with self.subTest(version=version, codec=codec):
                    chunk_size = CompressionHelper.COMPRESSION_CHUNK_SIZE_MAP[codec]
                    noise = random.Random(1234).randbytes(chunk_size)
                    chunks = [noise, bytes(chunk_size), b"tail"]
                    flags = 0x40 | codec
                    packed, blocks = CompressionHelper.chunk_based_compress(b"".join(chunks), flags, version)
                    self.assertEqual([block.flags for block in blocks], [0x40, flags, 0x40])
                    offset = 0
                    for chunk, block in zip(chunks, blocks):
                        self.assertEqual(block.offset, offset if version >= 9 else None)
                        self.assertEqual(block.uncompressedSize, len(chunk))
                        end = offset + block.compressedSize
                        decode = CompressionHelper.DECOMPRESSION_MAP[block.flags & 0x3F]
                        self.assertEqual(decode(packed[offset:end], block.uncompressedSize), chunk)
                        offset = (end + 15) // 16 * 16 if version >= 9 else end
                    self.assertEqual(offset, len(packed))

    def test_eight_workers_preserve_serial_blocks_across_windows(self):
        chunk_size = CompressionHelper.COMPRESSION_CHUNK_SIZE_MAP[CompressionFlags.LZ4]
        noise = random.Random(4321).randbytes(chunk_size)
        data = (noise + bytes(chunk_size) + b"AB" * (chunk_size // 2)) * 90 + b"short tail"
        for version, codec in ((8, CompressionFlags.LZ4), (9, CompressionFlags.LZ4HC)):
            with self.subTest(version=version, codec=codec):
                with patch.object(CompressionHelper, "_LZ4_WORKERS", 1024):
                    serial = CompressionHelper.chunk_based_compress(data, 0x40 | codec, version)
                pool = CompressionHelper._LZ4_POOL
                with patch.object(pool, "map", wraps=pool.map) as schedule:
                    parallel = CompressionHelper.chunk_based_compress(data, 0x40 | codec, version)
                self.assertEqual(CompressionHelper._LZ4_WORKERS, 8)
                self.assertGreater(schedule.call_count, 1)
                self.assertEqual(parallel, serial)


if __name__ == "__main__":
    unittest.main()
