"""Exercise the UnityPy writer shipped in the worker."""
import random
import unittest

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


if __name__ == "__main__":
    unittest.main()
